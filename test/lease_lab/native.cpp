#include "../../esp/motion/main/reflex/front_avoidance.hpp"
#include "simple/control.hpp"
#include "simple/protocol.hpp"

#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
constexpr uint64_t kLeaseUs = motion::reflex_timing::kLeaseUs;
constexpr uint64_t kAckTimeoutUs = motion::reflex_timing::kAckTimeoutUs;
constexpr uint8_t kDuty = 64;
constexpr simple::Action kDriveAction = simple::Action::Forward;

struct Stamps {
    uint64_t input_us{};
    uint64_t send_us{};
    uint64_t receive_us{};
    uint64_t enqueue_us{};
    uint64_t consume_us{};
    uint64_t decision_us{};
    uint64_t pwm_us{};
    uint64_t ack_us{};
};

struct Row {
    std::string scenario;
    std::string variant;
    std::string event;
    uint32_t seq{};
    uint32_t generation{};
    uint16_t ack_seq{};
    Stamps at{};
    bool oracle_fresh{};
    bool accepted{};
    bool ack_ok{};
    std::string phase;
    std::string lease_failure;
    std::string control_reason;
    int16_t pwm_left{};
    int16_t pwm_right{};
    std::string detail;
};

struct Checks {
    unsigned count{};
    std::vector<std::string> passed;

    void expect(bool condition, const std::string& label) {
        if (!condition) throw std::runtime_error("FAIL: " + label);
        ++count;
        passed.push_back(label);
    }
};

enum class Stage {
    Input,
    Send,
    Receive,
    AckRefresh,
    Decision,
    Enqueue,
    Consume,
    Pwm,
    AckFinal
};

struct ScheduledEvent {
    uint64_t at_us{};
    unsigned order{};
    Stage stage{};
    uint32_t seq{};
};

void run_schedule(std::vector<ScheduledEvent> events,
                  const std::function<void(const ScheduledEvent&)>& dispatch) {
    std::stable_sort(events.begin(), events.end(), [](const auto& a, const auto& b) {
        if (a.at_us != b.at_us) return a.at_us < b.at_us;
        return a.order < b.order;
    });
    for (const auto& event : events) dispatch(event);
}

const char* stage_name(Stage stage) {
    switch (stage) {
        case Stage::Input: return "input";
        case Stage::Send: return "send";
        case Stage::Receive: return "receive";
        case Stage::AckRefresh: return "ack_refresh";
        case Stage::Decision: return "decision";
        case Stage::Enqueue: return "enqueue";
        case Stage::Consume: return "consume";
        case Stage::Pwm: return "pwm";
        case Stage::AckFinal: return "ack";
    }
    return "unknown";
}

const char* lease_failure_name(motion::FrontAvoidance::LeaseFailure failure) {
    using Failure = motion::FrontAvoidance::LeaseFailure;
    switch (failure) {
        case Failure::None: return "none";
        case Failure::ReceiveGap: return "receive_gap";
        case Failure::ReceiveAge: return "receive_age";
        case Failure::InvalidTimestamp: return "invalid_timestamp";
    }
    return "unknown";
}

void expect_protocol(bool condition, const char* what) {
    if (!condition) throw std::runtime_error(std::string("protocol failure: ") + what);
}

void send_ack(simple::Control& control, uint64_t at_us, uint16_t seq) {
    simple::SpiStatus status{};
    status.applied_seq = seq;
    status.left_count = uint32_t(seq) * 3U;
    status.right_count = uint32_t(seq) * 5U;
    const auto bytes = simple::encode_spi_status(status);
    simple::SpiStatus decoded{};
    expect_protocol(simple::decode_spi_status(bytes, decoded), "decode SPI ACK/status");
    expect_protocol(decoded.applied_seq == seq, "SPI ACK sequence round trip");
    control.fpga(decoded, at_us / 1000U);
}

simple::SpiCommand send_pwm(simple::Control& control, uint64_t at_us, uint16_t seq) {
    control.tick(at_us / 1000U);
    const auto state = control.state();
    const simple::SpiCommand command{seq, state.left, state.right};
    const auto bytes = simple::encode_spi_command(command);
    simple::SpiCommand decoded{};
    expect_protocol(simple::decode_spi_command(bytes, decoded), "decode SPI PWM command");
    expect_protocol(decoded.seq == seq && decoded.left == state.left && decoded.right == state.right,
                    "SPI PWM sequence/duty round trip");

    // Exercise the real UART MotionState encoder/parser too, so the timeline's
    // reported control decision is checked against the repository protocol.
    const auto frame = simple::make_motion_state(seq, state);
    std::array<uint8_t, simple::kMaxFrame> wire{};
    const auto length = simple::encode_uart(frame, wire.data(), wire.size());
    expect_protocol(length == size_t(frame.size) + 9U, "encode MotionState UART frame");
    simple::UartParser parser;
    simple::Frame parsed{};
    bool complete = false;
    for (size_t i = 0; i < length; ++i) complete = parser.push(wire[i], parsed) || complete;
    simple::MotionState decoded_state{};
    expect_protocol(complete && simple::parse_motion_state(parsed, decoded_state),
                    "parse MotionState UART frame");
    expect_protocol(decoded_state.left == state.left && decoded_state.right == state.right &&
                        decoded_state.reason == state.reason,
                    "MotionState output round trip");
    return decoded;
}

motion::UltrasonicRanges clear_ranges(uint64_t at_us) {
    return {motion::UltrasonicRange{900, at_us}, {}, {}};
}

void record(std::vector<Row>& rows, const std::string& scenario, const std::string& variant,
            const std::string& event, uint32_t seq, const Stamps& stamps, bool oracle_fresh,
            bool accepted, bool ack_ok, const motion::FrontAvoidance* avoidance,
            const simple::Control& control, const std::string& detail) {
    const auto state = control.state();
    Row row{};
    row.scenario = scenario;
    row.variant = variant;
    row.event = event;
    row.seq = seq;
    row.generation = state.generation;
    row.ack_seq = state.applied_seq;
    row.at = stamps;
    row.oracle_fresh = oracle_fresh;
    row.accepted = accepted;
    row.ack_ok = ack_ok;
    row.phase = avoidance ? motion::FrontAvoidance::phase_name(avoidance->phase()) : "n/a";
    row.lease_failure = avoidance ? lease_failure_name(avoidance->lease_failure()) : "n/a";
    row.control_reason = simple::reason_name(state.reason);
    row.pwm_left = state.left;
    row.pwm_right = state.right;
    row.detail = detail;
    rows.push_back(std::move(row));
}

void record_stage(std::vector<Row>& rows, const std::string& scenario, const std::string& variant,
                  Stage stage, uint32_t seq, const Stamps& stamps, bool oracle_fresh,
                  bool accepted, bool ack_ok, const motion::FrontAvoidance* avoidance,
                  const simple::Control& control, const std::string& detail) {
    record(rows, scenario, variant, stage_name(stage), seq, stamps, oracle_fresh,
           accepted, ack_ok, avoidance, control, detail);
}

void prime_control(simple::Control& control, uint64_t at_us, Checks& checks) {
    send_ack(control, at_us, 1);
    checks.expect(control.manual(kDriveAction, kDuty, at_us / 1000U),
                  "initial Manual command accepted with a fresh FPGA link");
    (void)send_pwm(control, at_us + 1000U, 1); // one tick wakes the driver
    (void)send_pwm(control, at_us + 2000U, 2);
    send_ack(control, at_us + 3000U, 2);
}

void write_outputs(const std::filesystem::path& directory, const std::vector<Row>& rows,
                   const Checks& checks) {
    std::filesystem::create_directories(directory);
    const auto csv_path = directory / "lease_lab_timeline.csv";
    std::ofstream csv(csv_path, std::ios::binary);
    if (!csv) throw std::runtime_error("cannot create " + csv_path.string());
    csv << "scenario,variant,event,seq,generation,ack_seq,input_us,send_us,receive_us,enqueue_us,consume_us,decision_us,pwm_us,ack_us,oracle_receive_fresh,accepted,ack_ok,phase,lease_failure,control_reason,pwm_left,pwm_right,detail\n";
    const auto csv_quote = [](const std::string& value) {
        std::string out = "\"";
        for (const char ch : value) {
            if (ch == '\"') out += "\"\"";
            else out += ch;
        }
        return out + "\"";
    };
    for (const auto& row : rows) {
        csv << csv_quote(row.scenario) << ',' << csv_quote(row.variant) << ',' << csv_quote(row.event) << ','
            << row.seq << ',' << row.generation << ',' << row.ack_seq << ','
            << row.at.input_us << ',' << row.at.send_us << ',' << row.at.receive_us << ','
            << row.at.enqueue_us << ',' << row.at.consume_us << ',' << row.at.decision_us << ','
            << row.at.pwm_us << ',' << row.at.ack_us << ',' << (row.oracle_fresh ? "true" : "false") << ','
            << (row.accepted ? "true" : "false") << ',' << (row.ack_ok ? "true" : "false") << ','
            << csv_quote(row.phase) << ',' << csv_quote(row.lease_failure) << ','
            << csv_quote(row.control_reason) << ',' << row.pwm_left << ',' << row.pwm_right << ','
            << csv_quote(row.detail) << '\n';
    }
    csv.close();
    if (!csv) throw std::runtime_error("failed writing " + csv_path.string());

    const auto json_path = directory / "lease_lab_timeline.json";
    std::ofstream json(json_path, std::ios::binary);
    if (!json) throw std::runtime_error("cannot create " + json_path.string());
    const auto escape = [](const std::string& value) {
        std::ostringstream out;
        for (const unsigned char ch : value) {
            switch (ch) {
                case '\\': out << "\\\\"; break;
                case '\"': out << "\\\""; break;
                case '\n': out << "\\n"; break;
                case '\r': out << "\\r"; break;
                case '\t': out << "\\t"; break;
                default:
                    if (ch < 0x20) out << "?";
                    else out << char(ch);
            }
        }
        return out.str();
    };
    json << "{\n  \"schema\": \"awcar-lease-lab/v1\",\n"
         << "  \"model\": \"deterministic native event schedule; no ESP/FreeRTOS execution claim\",\n"
         << "  \"assertion_count\": " << checks.count << ",\n  \"assertions\": [\n";
    for (size_t i = 0; i < checks.passed.size(); ++i) {
        json << "    \"" << escape(checks.passed[i]) << "\"";
        json << (i + 1U == checks.passed.size() ? "\n" : ",\n");
    }
    json << "  ],\n  \"timeline\": [\n";
    for (size_t i = 0; i < rows.size(); ++i) {
        const auto& row = rows[i];
        json << "    {\"scenario\":\"" << escape(row.scenario) << "\",\"variant\":\""
             << escape(row.variant) << "\",\"event\":\"" << escape(row.event)
             << "\",\"seq\":" << row.seq
             << ",\"generation\":" << row.generation << ",\"ack_seq\":" << row.ack_seq
             << ",\"input_us\":" << row.at.input_us << ",\"send_us\":" << row.at.send_us
             << ",\"receive_us\":" << row.at.receive_us << ",\"enqueue_us\":" << row.at.enqueue_us
             << ",\"consume_us\":" << row.at.consume_us << ",\"decision_us\":" << row.at.decision_us
             << ",\"pwm_us\":" << row.at.pwm_us << ",\"ack_us\":" << row.at.ack_us
             << ",\"oracle_receive_fresh\":" << (row.oracle_fresh ? "true" : "false")
             << ",\"accepted\":" << (row.accepted ? "true" : "false")
             << ",\"ack_ok\":" << (row.ack_ok ? "true" : "false")
             << ",\"phase\":\"" << escape(row.phase) << "\",\"lease_failure\":\""
             << escape(row.lease_failure) << "\",\"control_reason\":\""
             << escape(row.control_reason) << "\",\"pwm_left\":" << row.pwm_left
             << ",\"pwm_right\":" << row.pwm_right << ",\"detail\":\""
             << escape(row.detail) << "\"}" << (i + 1U == rows.size() ? "\n" : ",\n");
    }
    json << "  ]\n}\n";
    json.close();
    if (!json) throw std::runtime_error("failed writing " + json_path.string());
}

void run_boundary_case(uint64_t gap_us, bool test_receive_gap,
                       std::vector<Row>& rows, Checks& checks) {
    const std::string scenario = test_receive_gap ? "receive_gap_boundary" : "receive_age_boundary";
    const std::string variant = "firmware_core";
    constexpr uint64_t start_us = 1000000;
    const uint64_t receive_us = start_us + gap_us;
    const uint64_t decision_us = test_receive_gap ? receive_us + 20000U : receive_us;
    const uint64_t ack_before_us = decision_us - 10000U;
    const uint64_t pwm_us = decision_us + 1000U;
    const uint64_t ack_us = pwm_us + 1000U;
    const uint32_t seq = uint32_t(gap_us);

    motion::FrontAvoidance avoidance;
    simple::Control control(11);
    checks.expect(avoidance.renew(start_us, kDuty), "boundary setup starts an avoidance lease");
    prime_control(control, start_us, checks);

    const uint64_t frame_input_us = (test_receive_gap ? receive_us : start_us) - 300U;
    const uint64_t frame_send_us = (test_receive_gap ? receive_us : start_us) - 100U;
    Stamps stamps{frame_input_us, frame_send_us, test_receive_gap ? receive_us : start_us,
                  test_receive_gap ? receive_us : start_us, decision_us, decision_us, pwm_us, ack_us};
    const bool oracle_fresh = test_receive_gap && gap_us < kLeaseUs;
    bool accepted = false;
    record(rows, scenario, variant, "input", seq, stamps, oracle_fresh, false, true,
           &avoidance, control, "user intent enters the deterministic schedule");
    record(rows, scenario, variant, "send", seq, stamps, oracle_fresh, false, true,
           &avoidance, control, "browser send timestamp; not a Motion receive");
    if (!test_receive_gap) {
        record(rows, scenario, variant, "receive", seq, stamps, false, false, true,
               &avoidance, control, "no new frame; age from last receive");
    } else {
        record(rows, scenario, variant, "receive", seq, stamps, oracle_fresh, false, true,
               &avoidance, control, "complete frame receive");
    }
    if (test_receive_gap) {
        accepted = avoidance.renew(receive_us, kDuty);
        record(rows, scenario, variant, "enqueue", seq, stamps, oracle_fresh, accepted, true,
               &avoidance, control, "receive timestamp enters HoldBatch as scalar");
    } else {
        record(rows, scenario, variant, "enqueue", seq, stamps, false, false, true,
               &avoidance, control, "no new frame enqueued in this age-only case");
    }
    send_ack(control, ack_before_us, uint16_t(seq));
    Stamps ack_refresh_stamps = stamps;
    ack_refresh_stamps.ack_us = ack_before_us;
    record(rows, scenario, variant, "ack_refresh", seq, ack_refresh_stamps, oracle_fresh, false, true,
           &avoidance, control, "fresh SPI ACK before the lease decision");
    record(rows, scenario, variant, "consume", seq, stamps, oracle_fresh, accepted, true,
           &avoidance, control, "control consumes the scheduled input snapshot");
    const auto action = avoidance.update(decision_us, clear_ranges(decision_us), true,
                                         ack_before_us, {}, motion::kDefaultClearanceMm,
                                         decision_us);
    accepted = accepted || action == simple::Action::Forward;
    if (test_receive_gap && action == simple::Action::Forward)
        checks.expect(oracle_fresh, scenario + " accepts only a sub-250ms gap");
    else if (test_receive_gap)
        checks.expect(!oracle_fresh, scenario + " rejects the exact/over lease boundary");
    checks.expect((gap_us == 249999U) == (action == simple::Action::Forward),
                  scenario + " expected result at " + std::to_string(gap_us) + "us");
    if (gap_us >= kLeaseUs) {
        checks.expect(avoidance.phase() == motion::FrontAvoidance::Phase::LeaseExpired,
                      scenario + " latches lease expiry");
        checks.expect(avoidance.lease_failure() == (test_receive_gap
                          ? motion::FrontAvoidance::LeaseFailure::ReceiveGap
                          : motion::FrontAvoidance::LeaseFailure::ReceiveAge),
                      scenario + " reports the expected failure source");
    }

    (void)control.manual(action, action == simple::Action::Forward ? avoidance.duty() : 0,
                         decision_us / 1000U);
    record(rows, scenario, variant, "decision", seq, stamps, oracle_fresh, accepted, true,
           &avoidance, control, "lease=" + std::to_string(gap_us) + "us; threshold is >=250000us");
    const auto pwm = send_pwm(control, pwm_us, uint16_t(seq));
    checks.expect((pwm.left != 0) == (gap_us == 249999U),
                  scenario + " PWM matches lease decision at " + std::to_string(gap_us) + "us");
    record(rows, scenario, variant, "pwm", seq, stamps, oracle_fresh, accepted, true,
           &avoidance, control, "decoded SPI command " + std::to_string(pwm.left) + "," +
               std::to_string(pwm.right));
    send_ack(control, ack_us, uint16_t(seq));
    record(rows, scenario, variant, "ack", seq, stamps, oracle_fresh, accepted, true,
           &avoidance, control, "SPI status ACK round-tripped");
}

void run_batch_variant(bool use_batch, std::vector<Row>& rows, Checks& checks) {
    constexpr uint64_t start_us = 2000000;
    constexpr uint32_t first_seq = 20;
    const std::string scenario = "regular_50ms_receives";
    const std::string variant = use_batch ? "hold_batch" : "scalar_latest_only";
    motion::FrontAvoidance avoidance;
    simple::Control control(12);
    checks.expect(avoidance.renew(start_us, kDuty), "batch comparison setup starts a lease");
    prime_control(control, start_us, checks);

    motion::HoldBatch batch;
    std::vector<uint64_t> receives;
    for (uint64_t at = start_us + 50000U; at <= start_us + 300000U; at += 50000U) {
        receives.push_back(at);
        batch.append(at);
    }
    checks.expect(batch.count == 6U && batch.first_us == start_us + 50000U &&
                      batch.last_us == start_us + 300000U && batch.max_gap_us == 50000U,
                  "HoldBatch retains all six regular 50ms receives");

    Stamps stamps{};
    stamps.input_us = receives.front() - 2000U;
    stamps.send_us = receives.front() - 1000U;
    stamps.receive_us = receives.front();
    stamps.enqueue_us = receives.back() + 100U;
    stamps.consume_us = receives.back() + 500U;
    stamps.decision_us = stamps.consume_us + 20000U;
    stamps.pwm_us = stamps.decision_us + 1000U;
    stamps.ack_us = stamps.pwm_us + 1000U;

    for (size_t i = 0; i < receives.size(); ++i) {
        Stamps frame = stamps;
        frame.input_us = receives[i] - 2000U;
        frame.send_us = receives[i] - 1000U;
        frame.receive_us = receives[i];
        frame.enqueue_us = receives[i] + 100U;
        record(rows, scenario, variant, "input", first_seq + uint32_t(i), frame, true, true,
               true, &avoidance, control, "user continues to hold Forward");
        record(rows, scenario, variant, "send", first_seq + uint32_t(i), frame, true, true,
               true, &avoidance, control, "50ms client heartbeat");
        record(rows, scenario, variant, "receive", first_seq + uint32_t(i), frame, true, true,
               true, &avoidance, control, "regular 50000us interval");
        record(rows, scenario, variant, "enqueue", first_seq + uint32_t(i), frame, true, true,
               true, &avoidance, control, "append receive timestamp to one-slot HoldBatch model");
    }

    const bool renewed = use_batch ? avoidance.renew(batch, kDuty)
                                   : avoidance.renew(batch.last_us, kDuty);
    checks.expect(renewed == use_batch,
                  variant + " result differs as expected for a 300ms overall span");
    record(rows, scenario, variant, "consume", first_seq + uint32_t(receives.size() - 1U),
           stamps, true, renewed, true, &avoidance, control,
           "count=" + std::to_string(batch.count) + "; max_gap_us=" +
               std::to_string(batch.max_gap_us) + "; scalar sees only last timestamp");
    send_ack(control, stamps.decision_us - 10000U, 30);
    Stamps ack_refresh_stamps = stamps;
    ack_refresh_stamps.ack_us = stamps.decision_us - 10000U;
    record(rows, scenario, variant, "ack_refresh", first_seq + uint32_t(receives.size() - 1U),
           ack_refresh_stamps, true, renewed, true, &avoidance, control, "fresh SPI ACK before decision");
    const auto action = avoidance.update(stamps.decision_us, clear_ranges(stamps.decision_us),
                                         true, stamps.decision_us - 10000U, {},
                                         motion::kDefaultClearanceMm, stamps.decision_us);
    checks.expect((action == simple::Action::Forward) == use_batch,
                  variant + " action matches continuity evidence");
    if (use_batch)
        checks.expect(avoidance.last_input_us() == batch.last_us,
                      "batch advances last_input_us to the newest receive");
    else
        checks.expect(avoidance.lease_failure() == motion::FrontAvoidance::LeaseFailure::ReceiveGap,
                      "scalar latest-only path reports the lost 300ms gap");
    (void)control.manual(action, action == simple::Action::Forward ? kDuty : 0,
                         stamps.decision_us / 1000U);
    record(rows, scenario, variant, "decision", first_seq + uint32_t(receives.size() - 1U),
           stamps, true, action == simple::Action::Forward, true, &avoidance, control,
           "FrontAvoidance decision after the consumed batch");
    const auto pwm = send_pwm(control, stamps.pwm_us, 31);
    checks.expect((pwm.left != 0) == use_batch, variant + " PWM follows renewal result");
    record(rows, scenario, variant, "pwm", 31, stamps, true, renewed, true,
           &avoidance, control, "actual Control output encoded as SPI PWM");
    send_ack(control, stamps.ack_us, 31);
    record(rows, scenario, variant, "ack", 31, stamps, true, renewed, true,
           &avoidance, control, "SPI status ACK round-tripped");
}

struct OracleFrame {
    uint32_t seq{};
    uint64_t input_us{};
    uint64_t send_us{};
    uint64_t receive_us{};
};

// Test-only oracle policy: a complete frame received before the cutoff may
// defer the modeled decision until Runtime has enqueued/consumed its timestamp.
// Runtime does not currently have this oracle/in-flight marker.
bool oracle_has_fresh_inflight(const OracleFrame& frame, uint64_t last_input_us,
                               uint64_t decision_us) {
    return frame.receive_us > last_input_us && frame.receive_us <= decision_us &&
           frame.receive_us - last_input_us < kLeaseUs;
}

void run_inflight_variant(bool use_oracle, const OracleFrame& frame,
                          std::vector<Row>& rows, Checks& checks) {
    constexpr uint64_t start_us = 4000000;
    const uint64_t deadline_us = start_us + kLeaseUs;
    const uint64_t enqueue_us = deadline_us + 1000U;
    const uint64_t consume_us = deadline_us + 2000U;
    const uint64_t pwm_us = consume_us + 1000U;
    const uint64_t ack_final_us = pwm_us + 1000U;
    const std::string scenario = frame.receive_us <= deadline_us
        ? "frame_received_before_deadline_enqueued_after" : "send_before_receive_after_deadline";
    const std::string variant = use_oracle ? "oracle_deferral_test_only" : "runtime_baseline";

    motion::FrontAvoidance avoidance;
    simple::Control control(13);
    checks.expect(avoidance.renew(start_us, kDuty), "in-flight setup starts a lease");
    prime_control(control, start_us, checks);

    Stamps stamps{frame.input_us, frame.send_us, frame.receive_us, enqueue_us, consume_us,
                  deadline_us, pwm_us, ack_final_us};
    const bool oracle_fresh = oracle_has_fresh_inflight(frame, start_us, deadline_us);
    const uint64_t ack_refresh_us = deadline_us - 10000U;
    motion::HoldBatch batch;
    bool deferred = false;
    bool renewed = false;
    bool decision_accepted = false;
    uint64_t last_ack_us = 0;
    std::string decision_detail;

    std::vector<ScheduledEvent> events{
        {ack_refresh_us, 0, Stage::AckRefresh, 40},
        {frame.input_us, 1, Stage::Input, frame.seq},
        {frame.send_us, 2, Stage::Send, frame.seq},
        {frame.receive_us, 3, Stage::Receive, frame.seq},
        {deadline_us, 4, Stage::Decision, frame.seq},
        {enqueue_us, 5, Stage::Enqueue, frame.seq},
        {consume_us, 6, Stage::Consume, frame.seq},
        {pwm_us, 7, Stage::Pwm, frame.seq},
        {ack_final_us, 8, Stage::AckFinal, frame.seq}
    };
    run_schedule(std::move(events), [&](const ScheduledEvent& event) {
        switch (event.stage) {
            case Stage::AckRefresh: {
                send_ack(control, event.at_us, uint16_t(event.seq));
                last_ack_us = event.at_us;
                Stamps event_stamps = stamps;
                event_stamps.ack_us = event.at_us;
                record_stage(rows, scenario, variant, event.stage, event.seq, event_stamps,
                             oracle_fresh, true, true, &avoidance, control,
                             "fresh SPI ACK before lease decision");
                break;
            }
            case Stage::Input:
            case Stage::Send:
            case Stage::Receive:
                record_stage(rows, scenario, variant, event.stage, event.seq, stamps,
                             oracle_fresh, false, true, &avoidance, control,
                             event.stage == Stage::Receive
                                 ? "oracle timestamp is full-frame receive time"
                                 : "client-side stage; does not renew Motion lease");
                break;
            case Stage::Decision: {
                deferred = use_oracle && oracle_fresh;
                if (deferred) {
                    control.tick(event.at_us / 1000U);
                    decision_detail = "deferred: oracle saw complete pre-deadline receive; enqueue is pending";
                } else {
                    const auto action = avoidance.update(event.at_us, clear_ranges(event.at_us),
                                                         true, last_ack_us, {},
                                                         motion::kDefaultClearanceMm, event.at_us);
                    decision_accepted = action == simple::Action::Forward;
                    (void)control.manual(action, decision_accepted ? kDuty : 0,
                                         event.at_us / 1000U);
                    control.tick(event.at_us / 1000U);
                    decision_detail = "baseline cutoff decision; no enqueued fresh frame available";
                }
                record_stage(rows, scenario, variant, event.stage, event.seq, stamps,
                             oracle_fresh, decision_accepted, true, &avoidance,
                             control, decision_detail);
                break;
            }
            case Stage::Enqueue:
                batch.append(frame.receive_us);
                record_stage(rows, scenario, variant, event.stage, event.seq, stamps,
                             oracle_fresh, batch.count == 1U, true, &avoidance, control,
                             "Runtime::drive-equivalent enqueue appends receive_us=" +
                                 std::to_string(frame.receive_us));
                break;
            case Stage::Consume: {
                renewed = avoidance.renew(batch, kDuty);
                simple::Action action = simple::Action::Neutral;
                if (renewed) {
                    action = avoidance.update(event.at_us, clear_ranges(event.at_us), true,
                                              last_ack_us, {}, motion::kDefaultClearanceMm,
                                              event.at_us);
                }
                decision_accepted = action == simple::Action::Forward;
                (void)control.manual(action, decision_accepted ? kDuty : 0,
                                     event.at_us / 1000U);
                control.tick(event.at_us / 1000U);
                checks.expect(renewed == (use_oracle && oracle_fresh),
                              variant + " renewal at consume matches oracle freshness");
                record_stage(rows, scenario, variant, event.stage, event.seq, stamps,
                             oracle_fresh, decision_accepted, true, &avoidance, control,
                             "batch_count=" + std::to_string(batch.count) +
                                 "; renewed=" + (renewed ? "true" : "false"));
                break;
            }
            case Stage::Pwm: {
                const auto pwm = send_pwm(control, event.at_us, uint16_t(event.seq));
                record_stage(rows, scenario, variant, event.stage, event.seq, stamps,
                             oracle_fresh, decision_accepted, true, &avoidance, control,
                             "decoded SPI PWM=" + std::to_string(pwm.left) + "," +
                                 std::to_string(pwm.right));
                break;
            }
            case Stage::AckFinal:
                send_ack(control, event.at_us, uint16_t(event.seq));
                record_stage(rows, scenario, variant, event.stage, event.seq, stamps,
                             oracle_fresh, decision_accepted, true, &avoidance, control,
                             "SPI status ACK round-tripped after PWM");
                break;
        }
    });

    const auto final_state = control.state();
    if (use_oracle && oracle_fresh) {
        checks.expect(deferred && renewed && decision_accepted,
                      "oracle defers and accepts a receive-before-deadline frame enqueued later");
        checks.expect(avoidance.phase() == motion::FrontAvoidance::Phase::Forward,
                      "fresh delayed enqueue leaves avoidance in Forward");
        checks.expect(final_state.left > 0 && final_state.right > 0,
                      "fresh delayed enqueue produces positive PWM");
    } else {
        checks.expect(!deferred && !renewed && !decision_accepted,
                      variant + " does not revive a frame received after the cutoff");
        checks.expect(avoidance.phase() == motion::FrontAvoidance::Phase::LeaseExpired,
                      variant + " latches stale receive as LeaseExpired");
        checks.expect(final_state.left == 0 && final_state.right == 0,
                      variant + " keeps PWM at zero for stale receive");
    }
}

void run_ack_loss(std::vector<Row>& rows, Checks& checks) {
    constexpr uint64_t start_us = 3000000;
    constexpr uint64_t decision_us = start_us + 150000U;
    constexpr uint64_t pwm_us = decision_us + 1000U;
    motion::FrontAvoidance avoidance;
    simple::Control control(14);
    checks.expect(avoidance.renew(start_us, kDuty), "ACK-loss setup starts a lease");
    prime_control(control, start_us, checks);
    motion::HoldBatch batch;
    batch.append(start_us + 50000U);
    checks.expect(avoidance.renew(batch, kDuty), "fresh receive keeps lease alive during ACK loss");
    const uint64_t last_ack_us = start_us + 3000U;
    Stamps stamps{start_us + 48000U, start_us + 49000U, start_us + 50000U,
                  start_us + 50100U, start_us + 60000U, decision_us, pwm_us, last_ack_us};
    record(rows, "independent_ack_loss", "firmware_core", "ack_last_good", 50, stamps,
           true, true, true, &avoidance, control, "last valid SPI status ACK");
    record(rows, "independent_ack_loss", "firmware_core", "input", 50, stamps,
           true, true, true, &avoidance, control, "user continues holding Forward");
    record(rows, "independent_ack_loss", "firmware_core", "send", 50, stamps,
           true, true, true, &avoidance, control, "client heartbeat before ACK timeout");
    record(rows, "independent_ack_loss", "firmware_core", "receive", 50, stamps,
           true, true, true, &avoidance, control, "fresh receive at +50ms");
    record(rows, "independent_ack_loss", "firmware_core", "enqueue", 50, stamps,
           true, true, true, &avoidance, control, "HoldBatch records the fresh receive");
    record(rows, "independent_ack_loss", "firmware_core", "consume", 50, stamps,
           true, true, true, &avoidance, control, "control consumes continuous receive evidence");
    checks.expect(decision_us - last_ack_us >= kAckTimeoutUs,
                  "ACK-loss schedule exceeds the real 50ms ACK freshness limit");
    const auto action = avoidance.update(decision_us, clear_ranges(decision_us), false,
                                         last_ack_us, {}, motion::kDefaultClearanceMm,
                                         decision_us);
    checks.expect(action == simple::Action::Neutral &&
                      avoidance.phase() == motion::FrontAvoidance::Phase::AckLost,
                  "stale ACK independently stops avoidance before lease expiry");
    checks.expect(avoidance.lease_failure() == motion::FrontAvoidance::LeaseFailure::None,
                  "ACK loss is not mislabeled as a receive lease failure");
    checks.expect(!avoidance.renew(start_us + 160000U, kDuty),
                  "ACK loss requires explicit release before another renewal");
    (void)control.manual(simple::Action::Neutral, 0, decision_us / 1000U);
    record(rows, "independent_ack_loss", "firmware_core", "decision", 50, stamps,
           true, false, false, &avoidance, control,
           "receive age=100ms (<250ms), ACK age>50ms");
    record(rows, "independent_ack_loss", "firmware_core", "ack_timeout", 50, stamps,
           true, false, false, &avoidance, control,
           "no new ACK; last acknowledged SPI sequence remains 2");
    const auto pwm = send_pwm(control, pwm_us, 50);
    checks.expect(pwm.left == 0 && pwm.right == 0, "ACK loss results in zero PWM");
    record(rows, "independent_ack_loss", "firmware_core", "pwm", 50, stamps,
           true, false, false, &avoidance, control, "zero PWM after ACK loss");
}

// Test-only Manual policy: anchor Control's existing deadline to the frame's
// receive timestamp. Control::tick at consume then expires already-old input.
bool receive_origin_manual(simple::Control& control, simple::Action action, uint8_t speed,
                           uint64_t receive_ms) {
    return control.manual(action, speed, receive_ms);
}

void run_manual_delay(uint64_t delay_ms, bool use_receive_origin,
                      std::vector<Row>& rows, Checks& checks) {
    constexpr uint64_t receive_us = 5000000;
    const uint64_t consume_us = receive_us + delay_ms * 1000U;
    const uint64_t pwm_us = consume_us + 1000U;
    const uint64_t ack_us = pwm_us + 1000U;
    const std::string scenario = "manual_500ms_delay_" + std::to_string(delay_ms) + "ms";
    const std::string variant = use_receive_origin ? "receive_origin_test_only" : "consume_origin_baseline";
    const uint32_t seq = uint32_t(60U + delay_ms);
    Stamps stamps{receive_us - 3000U, receive_us - 1000U, receive_us,
                  receive_us + 500U, consume_us, consume_us, pwm_us, ack_us};
    simple::Control control(15);
    const uint64_t receive_ms = receive_us / 1000U;
    const uint64_t consume_ms = consume_us / 1000U;
    record(rows, scenario, variant, "input", seq, stamps, delay_ms < 500U,
           false, false, nullptr, control, "user requests a Manual Forward hold");
    record(rows, scenario, variant, "send", seq, stamps, delay_ms < 500U,
           false, false, nullptr, control, "browser sends the command");
    record(rows, scenario, variant, "receive", seq, stamps, delay_ms < 500U,
           false, false, nullptr, control, "Motion captures receive timestamp");
    bool accepted = false;
    if (use_receive_origin) {
        send_ack(control, receive_us, uint16_t(seq));
        Stamps receive_ack_stamps = stamps;
        receive_ack_stamps.ack_us = receive_us;
        record(rows, scenario, variant, "ack", seq, receive_ack_stamps, delay_ms < 500U,
               false, true, nullptr, control, "FPGA status is fresh at the original receive time");
        record(rows, scenario, variant, "enqueue", seq, stamps, delay_ms < 500U,
               false, false, nullptr, control, "frame enters the modeled pending input");
        accepted = receive_origin_manual(control, kDriveAction, 60, receive_ms);
        const uint64_t ack_refresh_us = consume_us - 1000U;
        send_ack(control, ack_refresh_us, uint16_t(seq));
        Stamps ack_refresh_stamps = stamps;
        ack_refresh_stamps.ack_us = ack_refresh_us;
        record(rows, scenario, variant, "ack_refresh", seq, ack_refresh_stamps, delay_ms < 500U,
               accepted, true, nullptr, control, "independent SPI status refresh before Control::tick");
    } else {
        record(rows, scenario, variant, "enqueue", seq, stamps, delay_ms < 500U,
               false, false, nullptr, control, "frame enters the modeled pending input");
        const uint64_t ack_refresh_us = consume_us - 1000U;
        send_ack(control, ack_refresh_us, uint16_t(seq));
        Stamps ack_refresh_stamps = stamps;
        ack_refresh_stamps.ack_us = ack_refresh_us;
        record(rows, scenario, variant, "ack_refresh", seq, ack_refresh_stamps, delay_ms < 500U,
               false, true, nullptr, control, "FPGA status is fresh at consume");
        accepted = control.manual(kDriveAction, 60, consume_ms);
    }
    checks.expect(accepted,
                  variant + " admission at " + std::to_string(delay_ms) + "ms delay");
    record(rows, scenario, variant, "consume", seq, stamps, delay_ms < 500U,
           accepted, true, nullptr, control,
           use_receive_origin ? "test-only receive timestamp deadline origin"
                              : "baseline Control::manual starts 500ms at consume");

    control.tick(consume_ms); // decision/PWM loop at consume time
    record(rows, scenario, variant, "decision", seq, stamps, delay_ms < 500U,
           accepted, true, nullptr, control, "Control::tick at consume timestamp");
    const auto decision_state = control.state();
    const auto pwm = send_pwm(control, pwm_us, uint16_t(seq));
    const auto pwm_state = control.state();
    record(rows, scenario, variant, "pwm", seq, stamps, delay_ms < 500U,
           accepted, true, nullptr, control,
           "PWM=" + std::to_string(pwm.left) + "," + std::to_string(pwm.right));
    send_ack(control, ack_us, uint16_t(seq));
    record(rows, scenario, variant, "ack", seq, stamps, delay_ms < 500U,
           accepted, true, nullptr, control, "SPI status ACK round-tripped");

    if (delay_ms == 400U) {
        checks.expect(accepted && pwm_state.left > 0 && pwm_state.right > 0,
                      variant + " still drives when the received command has 100ms remaining");
    } else if (delay_ms == 499U) {
        if (use_receive_origin) {
            checks.expect(accepted && decision_state.action == simple::Action::Forward &&
                              decision_state.reason == simple::Reason::Waking &&
                              pwm_state.reason == simple::Reason::ManualTimeout && pwm_state.left == 0,
                          "receive-origin command is admitted at 499ms but wake consumes the final millisecond");
        } else {
            checks.expect(accepted && pwm_state.left > 0 && pwm_state.right > 0,
                          "consume-origin baseline extends the 499ms-delayed command");
        }
    } else if (delay_ms == 501U) {
        if (use_receive_origin) {
            checks.expect(accepted && pwm_state.left == 0 && pwm_state.right == 0 &&
                              pwm_state.reason == simple::Reason::ManualTimeout,
                          "receive-origin policy expires a frame consumed after 500ms before PWM");
        } else {
            checks.expect(accepted && pwm_state.left > 0 && pwm_state.right > 0,
                          "consume-origin baseline restarts a fresh 500ms lease after 501ms delay");
        }
    }
}

// Test-only timeout epoch barrier. This is not a replacement for an end-to-end
// freshness protocol: it cannot identify old frames BEFORE a timeout, or a
// client that improperly stamps an old input with a newly observed generation.
void run_manual_epoch(bool guard, std::vector<Row>& rows, Checks& checks) {
    const std::string scenario = "manual_timeout_old_vs_fresh_input";
    const std::string variant = guard ? "timeout_epoch_test_only" : "baseline";
    constexpr uint64_t start = 6000000;
    constexpr uint64_t cutoff = start + 500000;
    simple::Control control(21);
    prime_control(control, start, checks);
    const uint32_t old_generation = control.state().generation;

    struct Frame { uint32_t seq, generation; uint64_t input, sent, received; bool fresh; };
    const std::vector<Frame> frames{
        {81, old_generation, start, start + 100000, cutoff + 10000, false},
        {82, old_generation, start + 200000, start + 210000, cutoff + 30000, false},
        {83, 0, start + 200000, start + 220000, cutoff + 40000, false},
        {84, old_generation + uint32_t(guard), cutoff + 50000, cutoff + 51000, cutoff + 52000, true},
        {85, old_generation + uint32_t(guard), cutoff + 50000, cutoff + 59000, cutoff + 70000, false},
    };
    std::vector<ScheduledEvent> events{{cutoff, 0, Stage::Decision, 80},
        {cutoff + 20000, 0, Stage::Decision, 90}, // queued neutral
        {cutoff + 60000, 0, Stage::Decision, 91}}; // STOP after fresh drive
    for (const auto& f : frames) {
        events.push_back({f.input, 1, Stage::Input, f.seq});
        events.push_back({f.sent, 2, Stage::Send, f.seq});
        events.push_back({f.received, 3, Stage::Receive, f.seq});
        events.push_back({f.received + 100, 4, Stage::Enqueue, f.seq});
        events.push_back({f.received + 1000, 5, Stage::Consume, f.seq});
        events.push_back({f.received + 3000, 6, Stage::Pwm, f.seq});
        events.push_back({f.received + 4000, 7, Stage::AckFinal, f.seq});
    }
    bool accepted = false;
    run_schedule(std::move(events), [&](const ScheduledEvent& e) {
        if (e.seq == 80 || e.seq == 90 || e.seq == 91) {
            send_ack(control, e.at_us, uint16_t(e.seq));
            if (e.seq == 80) {
                (void)send_pwm(control, e.at_us, uint16_t(e.seq));
                checks.expect(control.state().reason == simple::Reason::ManualTimeout,
                              variant + " deadline expires at 500ms");
                if (guard) control.stop(simple::Reason::ManualTimeout);
                checks.expect(control.state().generation == old_generation + uint32_t(guard),
                              variant + " generation after timeout");
            } else if (e.seq == 90) {
                // Neutral remains unconditional, including a delayed neutral.
                (void)control.manual(simple::Action::Neutral, 0, e.at_us / 1000);
            } else {
                control.stop();
            }
            checks.expect(!control.driver_enabled() && control.state().left == 0 &&
                          control.state().right == 0, variant + " timeout/neutral/STOP zero");
            Stamps s{}; s.decision_us = s.pwm_us = e.at_us;
            record(rows, scenario, variant, e.seq == 80 ? "timeout" : e.seq == 90 ? "neutral" : "stop",
                   e.seq, s, false, false, true, nullptr, control, "unconditional zero control event");
            return;
        }
        const auto& f = *std::find_if(frames.begin(), frames.end(), [&](const Frame& x){return x.seq == e.seq;});
        Stamps s{f.input,f.sent,f.received,f.received+100,f.received+1000,
                 f.received+1000,f.received+3000,f.received+4000};
        const auto detail = "frame_generation=" + std::to_string(f.generation) +
                            (f.fresh ? "; new press after epoch observed" :
                             e.seq == 85 ? "; old drive delayed until after STOP (oracle)" : "; pre-timeout input (oracle)");
        const bool expected = e.seq != 85 && (!guard || f.fresh);
        if (e.stage == Stage::Consume) {
            send_ack(control,e.at_us,uint16_t(e.seq));
            const auto g = control.state().generation;
            const bool generation_valid = f.generation == g || (!guard && f.generation == 0);
            accepted = generation_valid && control.manual(kDriveAction, kDuty, e.at_us/1000);
            checks.expect(accepted == expected, variant + " admission seq " + std::to_string(e.seq));
            control.tick(e.at_us/1000); // wake driver before later PWM tick
        } else if (e.stage == Stage::Pwm) {
            const auto pwm = send_pwm(control,e.at_us,uint16_t(e.seq));
            checks.expect((pwm.left != 0 && pwm.right != 0) == expected,
                          variant + " PWM seq " + std::to_string(e.seq));
        } else if (e.stage == Stage::AckFinal) {
            send_ack(control,e.at_us,uint16_t(e.seq));
        }
        const bool decided = e.stage == Stage::Consume || e.stage == Stage::Pwm || e.stage == Stage::AckFinal;
        record_stage(rows,scenario,variant,e.stage,e.seq,s,f.fresh,decided && accepted,true,nullptr,control,detail);
    });
    // STOP advances generation in the real Control. Reject old epoch before
    // calling manual, and keep output neutral even with healthy synthetic ACK.
    const auto stopped_generation = control.state().generation;
    checks.expect(stopped_generation != frames.back().generation, variant + " STOP invalidates prior epoch");
    checks.expect(!control.driver_enabled() && control.state().left == 0, variant + " no old output after STOP");
}

} // namespace

int main() {
    try {
        const std::filesystem::path output = std::filesystem::path("build") / "lease_lab";
        std::vector<Row> rows;
        Checks checks;

        for (const uint64_t gap : {249999ULL, 250000ULL, 250001ULL}) {
            run_boundary_case(gap, true, rows, checks);
            run_boundary_case(gap, false, rows, checks);
        }

        run_batch_variant(true, rows, checks);
        run_batch_variant(false, rows, checks);

        run_ack_loss(rows, checks);

        const OracleFrame fresh{70, 4247000, 4249000, 4249999};
        const OracleFrame stale{71, 4247000, 4249000, 4250001};
        run_inflight_variant(false, fresh, rows, checks);
        run_inflight_variant(true, fresh, rows, checks);
        run_inflight_variant(false, stale, rows, checks);
        run_inflight_variant(true, stale, rows, checks);

        for (const uint64_t delay : {400ULL, 499ULL, 501ULL}) {
            run_manual_delay(delay, false, rows, checks);
            run_manual_delay(delay, true, rows, checks);
        }

        run_manual_epoch(false, rows, checks);
        run_manual_epoch(true, rows, checks);

        write_outputs(output, rows, checks);
        std::cout << "PASS lease_lab assertions=" << checks.count
                  << " timeline_rows=" << rows.size() << '\n'
                  << "CSV " << (output / "lease_lab_timeline.csv").string() << '\n'
                  << "JSON " << (output / "lease_lab_timeline.json").string() << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
