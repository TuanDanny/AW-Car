#include "runtime.hpp"
#include "network_activity.hpp"
#include "ultrasonic.hpp"
#include "laser_diag.hpp"
#include "sensor_telemetry.hpp"
#include <algorithm>
#include <cstring>
#include <inttypes.h>
#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "led_strip.h"
#include "management.hpp"

namespace motion {
namespace {
constexpr auto kUart=UART_NUM_1;
constexpr auto kDriver=GPIO_NUM_10;
constexpr bool kPidEnabled=false; // Enable only after two encoders + physical calibration.
static_assert(!kPidEnabled,"PID requires calibrated two-wheel measurements");
uint64_t us() { return uint64_t(esp_timer_get_time()); }
}
Runtime& Runtime::get() { static Runtime runtime;return runtime; }
void Runtime::wake() { if(control_task_) xTaskNotifyGive(control_task_); }
void Runtime::hold_driver_disabled() {
    // Preload the output latch before enabling output. Keep input enabled for readback.
    ESP_ERROR_CHECK(gpio_set_level(kDriver,0));
    gpio_config_t pin{};
    pin.pin_bit_mask=1ULL<<kDriver;
    pin.mode=GPIO_MODE_INPUT_OUTPUT;
    pin.pull_down_en=GPIO_PULLDOWN_ENABLE;
    ESP_ERROR_CHECK(gpio_config(&pin));
}
void Runtime::start() {
    simple::StartupConfig startup{};
#ifdef CONFIG_SIMPLE_STARTUP_ENABLED
    startup={true,CONFIG_SIMPLE_STARTUP_GAIN_PERCENT,CONFIG_SIMPLE_STARTUP_TAU_MS};
#endif
    core_=simple::Control(esp_random(),startup);
    maintenance_requested_=management::boot_pending();
    // CS is inactive before ownership moves to SPI2. No old permit/handshake outputs.
    ESP_ERROR_CHECK(gpio_set_direction(GPIO_NUM_39,GPIO_MODE_OUTPUT));ESP_ERROR_CHECK(gpio_set_level(GPIO_NUM_39,1));
    spi_bus_config_t bus{};bus.mosi_io_num=42;bus.miso_io_num=41;bus.sclk_io_num=40;
    bus.quadwp_io_num=-1;bus.quadhd_io_num=-1;bus.max_transfer_sz=32;
    ESP_ERROR_CHECK(spi_bus_initialize(SPI2_HOST,&bus,SPI_DMA_DISABLED));
    spi_device_interface_config_t device{};device.clock_speed_hz=1000000;device.mode=0;device.spics_io_num=39;
    device.queue_size=1;device.cs_ena_pretrans=2;device.cs_ena_posttrans=2;
    ESP_ERROR_CHECK(spi_bus_add_device(SPI2_HOST,&device,&spi_));
    uart_config_t uart{};uart.baud_rate=460800;uart.data_bits=UART_DATA_8_BITS;uart.parity=UART_PARITY_DISABLE;
    uart.stop_bits=UART_STOP_BITS_1;uart.flow_ctrl=UART_HW_FLOWCTRL_DISABLE;uart.source_clk=UART_SCLK_DEFAULT;
    ESP_ERROR_CHECK(uart_param_config(kUart,&uart));
    ESP_ERROR_CHECK(uart_set_pin(kUart,13,14,UART_PIN_NO_CHANGE,UART_PIN_NO_CHANGE));
    ESP_ERROR_CHECK(uart_driver_install(kUart,2048,0,16,&uart_events_,0));
    uart_out_=xQueueCreate(4,sizeof(simple::Frame));configASSERT(uart_out_);
    configASSERT(xTaskCreatePinnedToCore(control_entry,"car_control",6144,this,12,&control_task_,1)==pdPASS);
    configASSERT(xTaskCreatePinnedToCore(uart_entry,"brain_uart",4096,this,11,nullptr,1)==pdPASS);
    configASSERT(xTaskCreatePinnedToCore(log_entry,"car_log",6144,this,2,nullptr,0)==pdPASS);
}
void Runtime::stop(simple::Reason reason) {
    portENTER_CRITICAL(&mux_);pending_.stop=true;pending_.stop_reason=reason;pending_.stop_us=us();portEXIT_CRITICAL(&mux_);wake();
}
void Runtime::mode(simple::Mode mode) {
    portENTER_CRITICAL(&mux_);pending_.mode=true;pending_.new_mode=mode;pending_.source=Source::None;pending_.command_us=us();portEXIT_CRITICAL(&mux_);wake();
}
void Runtime::disconnect() {
    portENTER_CRITICAL(&mux_);pending_.disconnected=true;portEXIT_CRITICAL(&mux_);wake();
}
void Runtime::drive(simple::Action action,uint8_t speed,uint32_t probe_token,uint32_t generation,bool avoid,
                    uint64_t received_us,uint32_t hold_seq,uint32_t client_ms) {
    portENTER_CRITICAL(&mux_);
    if (!received_us) received_us=us();
    if(action==simple::Action::Neutral || !speed) {
        pending_.neutral=true;pending_.source=Source::None;pending_.command_us=received_us;
        pending_.hold={};
        portEXIT_CRITICAL(&mux_);wake();return;
    }
    const bool retain=!probe_token && pending_.probe_token && pending_.source==Source::Manual &&
        pending_.action==action && pending_.speed==speed && pending_.avoid==avoid && pending_.drive_generation==generation;
    // Heartbeat freshness and latency-probe origin are different clocks in
    // the mailbox: retaining a probe must never retain an old lease timestamp.
    if (pending_.source!=Source::Manual || pending_.drive_generation!=generation || pending_.avoid!=avoid)
        pending_.hold={};
    pending_.hold.append(received_us);
    pending_.hold_seq=hold_seq;
    pending_.command_us=received_us;
    ++snapshot_.hold.received;
    snapshot_.hold.rx_us=received_us;
    snapshot_.hold.seq=hold_seq;
    snapshot_.hold.client_ms=client_ms;
    snapshot_.hold.generation=generation;
    if(!retain) { pending_.probe_token=probe_token;pending_.probe_us=pending_.command_us; }
    pending_.source=Source::Manual;pending_.action=action;pending_.speed=speed;
    pending_.avoid=avoid;pending_.drive_generation=generation;
    portEXIT_CRITICAL(&mux_);wake();
}
void Runtime::set_clearance(uint16_t mm) {
    if (!valid_clearance_mm(mm)) return;
    portENTER_CRITICAL(&mux_);
    pending_.clearance_mm = mm;
    portEXIT_CRITICAL(&mux_);
    wake();
}
bool Runtime::listen(bool enabled) {
    simple::Frame f{simple::Type::Listen,0,1,{}};f.payload[0]=enabled?1:0;return xQueueSend(uart_out_,&f,0)==pdTRUE;
}
bool Runtime::wifi(const char* ssid,size_t n,const char* password,size_t p) {
    if(!n || n>32 || p>64) return false;
    simple::Frame f{simple::Type::WifiConfig,0,uint8_t(2+n+p),{}};
    f.payload[0]=uint8_t(n);f.payload[1]=uint8_t(p);
    std::memcpy(f.payload.data()+2,ssid,n);std::memcpy(f.payload.data()+2+n,password,p);
    // STOP is signaled before credentials can leave for the lower priority UART task.
    stop();return xQueueSend(uart_out_,&f,0)==pdTRUE;
}
Snapshot Runtime::snapshot() {
    portENTER_CRITICAL(&mux_);const auto copy=snapshot_;portEXIT_CRITICAL(&mux_);return copy;
}
bool Runtime::network_busy() {
    portENTER_CRITICAL(&mux_);
    const bool busy=FrontAvoidance::searching(snapshot_.front_avoidance) ||
        snapshot_.front_avoidance==FrontAvoidance::Phase::GuardBlocked ||
        network_motion_busy(snapshot_.car,pending_.source!=Source::None,management::update_busy());
    portEXIT_CRITICAL(&mux_);return busy;
}
bool Runtime::begin_update() {
    maintenance_ready_=false;maintenance_requested_=true;wake();
    const auto deadline=us()/1000+1000;
    while(!maintenance_ready_ && us()/1000<deadline) vTaskDelay(pdMS_TO_TICKS(5));
    return maintenance_ready_ && gpio_get_level(kDriver)==0;
}
void Runtime::end_update() {
    // Discard every queued input before allowing a new, explicit command.
    portENTER_CRITICAL(&mux_);pending_=Pending{};portEXIT_CRITICAL(&mux_);
    maintenance_ready_=false;maintenance_requested_=false;wake();
}
void Runtime::check_local_boot() {
    const auto at=control_at_.load();
    if(maintenance_ready_ && at && uint32_t(us()/1000)-at<100 && gpio_get_level(kDriver)==0 &&
       management::confirm_local_boot()==ESP_OK) end_update();
}
void Runtime::accept(const simple::Frame& f) {
    simple::BrainState brain;simple::AiMove ai;simple::ModeRequest voice;
    auto move_frame=f;
    const bool auto_start=f.type==simple::Type::AutoStart;
    if(auto_start) move_frame.type=simple::Type::AiMove;
    portENTER_CRITICAL(&mux_);++snapshot_.uart_rx;portEXIT_CRITICAL(&mux_);
    if(simple::parse_brain_state(f,brain)) {
        portENTER_CRITICAL(&mux_);pending_.brain=true;pending_.brain_state=brain;pending_.brain_at=us()/1000;portEXIT_CRITICAL(&mux_);wake();
    } else if(simple::parse_ai_move(move_frame,ai) && (!auto_start || (ai.action==simple::Action::Forward && ai.speed && !ai.duration_ms))) {
        portENTER_CRITICAL(&mux_);
        // A command that cannot own the current mode must not overwrite a
        // queued Manual heartbeat. Control still validates AI again on consume.
        if (snapshot_.car.mode==simple::Mode::Ai && ai.generation==snapshot_.car.generation) {
            pending_.source=Source::Ai;pending_.ai=ai;pending_.autonomous=auto_start;pending_.command_us=us();pending_.hold={};
        } else ++snapshot_.rejected;
        portEXIT_CRITICAL(&mux_);wake();
    } else if(simple::parse_mode_request(f,voice)) {
        portENTER_CRITICAL(&mux_);pending_.voice_mode=true;pending_.voice_request=voice;pending_.voice_received_us=us();portEXIT_CRITICAL(&mux_);wake();
    } else if(f.type==simple::Type::Stop && f.size==0) stop();
    else { portENTER_CRITICAL(&mux_);++snapshot_.uart_errors;portEXIT_CRITICAL(&mux_); }
}
void Runtime::control_loop() {
    uint16_t seq=0,last_tx=0;bool have_tx=false;simple::SpiStatus fpga{};
    int16_t last_left=0,last_right=0;
    uint64_t intent_us=0,last_intent_us=0;
    uint32_t armed_probe=0,armed_generation=0,last_probe=0,last_probe_generation=0;
    uint64_t probe_received_us=0,last_probe_received_us=0;
    bool previous_zero=false;unsigned zero_acks=0;
    FrontAvoidance avoidance;
    bool autonomous=false;
    uint32_t auto_generation=0;
    uint8_t auto_duty=0;
    uint16_t clearance_mm = kDefaultClearanceMm;
    bool avoidance_zero_ack = false;
    uint64_t last_spi_ack_us = 0;
    uint64_t last_spi_end_us = 0;
    uint32_t consumed_hold_seq=0, consumed_hold_generation=0;
    for(;;) {
        ulTaskNotifyTake(pdTRUE,pdMS_TO_TICKS(5));
        portENTER_CRITICAL(&mux_);const auto inputs=pending_;pending_=Pending{};
        const uint64_t lease_now=us();portEXIT_CRITICAL(&mux_);
        const uint64_t now=lease_now/1000;
        control_at_=uint32_t(now);
        const auto previous_phase=avoidance.phase();
        const auto previous_hold_us=avoidance.last_input_us();
        const bool requested=maintenance_requested_.load();
        const bool transition=core_.maintaining()!=requested;
        if(transition) {
            core_.maintenance(requested);zero_acks=0;maintenance_ready_=false;
        }
        if(inputs.brain) core_.brain(inputs.brain_state,inputs.brain_at);
        const bool change_clearance = !requested && !transition && inputs.clearance_mm &&
            inputs.clearance_mm != clearance_mm && core_.state().mode == simple::Mode::Manual;
        if (change_clearance) clearance_mm = inputs.clearance_mm;
        if (requested || transition || inputs.stop || inputs.neutral || inputs.mode || inputs.voice_mode || inputs.disconnected || change_clearance)
            avoidance.cancel();
        if(autonomous && (requested || transition || inputs.stop || inputs.neutral || inputs.mode || inputs.voice_mode || inputs.disconnected || change_clearance || inputs.source==Source::Ai)) {
            autonomous=false;avoidance.cancel();
            core_.ai({auto_generation,simple::Action::Neutral,0,100},now);
        }
        bool rejected=false, renew_attempted=false, voice_applied=false;
        if(requested || transition) rejected=inputs.source!=Source::None || inputs.mode;
        else if(inputs.stop || change_clearance) core_.stop(inputs.stop ? inputs.stop_reason : simple::Reason::Stop);
        else {
            if(inputs.disconnected) core_.disconnect();
            if(inputs.mode) core_.set_mode(inputs.new_mode);
            if(inputs.voice_mode && !inputs.mode && !inputs.disconnected && !inputs.neutral && inputs.source==Source::None &&
               lease_now>=inputs.voice_received_us && lease_now-inputs.voice_received_us<=500000) {
                voice_applied=core_.request_mode(inputs.voice_request,now);
                rejected=!voice_applied;
            }
            if(inputs.neutral) {
                core_.manual(simple::Action::Neutral,0,now);
                rejected=inputs.source!=Source::None;
            } else if(inputs.source==Source::Manual) {
                const auto before=core_.state();
                rejected = inputs.disconnected || inputs.mode ||
                    (inputs.drive_generation && inputs.drive_generation != before.generation);
                if (!rejected && inputs.avoid) {
                    renew_attempted = have_tx && core_.fpga_connected(now) && before.mode == simple::Mode::Manual;
                    rejected = !renew_attempted || !avoidance.renew(inputs.hold, inputs.speed, inputs.action);
                    if (rejected) core_.manual(simple::Action::Neutral,0,now);
                } else if (!rejected) {
                    avoidance.cancel();
                    rejected = !core_.manual(inputs.action,inputs.speed,now);
                }
                if(!rejected) {
                    consumed_hold_seq=inputs.hold_seq;
                    consumed_hold_generation=inputs.drive_generation;
                    const bool changed=before.action!=inputs.action || before.speed!=inputs.speed;
                    if(changed || inputs.probe_token) armed_probe=inputs.probe_token;
                    if(changed) intent_us=inputs.command_us;
                    if(inputs.probe_token) {
                        armed_generation=core_.state().generation;
                        probe_received_us=inputs.probe_us;
                    }
                }
            } else if(inputs.source==Source::Ai) {
                if(inputs.autonomous) {
                    rejected=inputs.mode || inputs.voice_mode || inputs.disconnected ||
                        !core_.ai({inputs.ai.generation,simple::Action::Neutral,0,100},now);
                    if(!rejected) {
                        auto_generation=inputs.ai.generation;auto_duty=inputs.ai.speed;
                        avoidance.cancel();autonomous=avoidance.renew(lease_now,auto_duty);
                    }
                } else rejected=!core_.ai(inputs.ai,now);
            }
        }
        if(inputs.voice_mode) {
            const auto current=core_.state();
            const bool applied=voice_applied && !requested && !transition && !inputs.stop && !change_clearance && !inputs.mode && !inputs.disconnected &&
                !inputs.neutral && inputs.source==Source::None && !rejected && current.generation!=inputs.voice_request.generation &&
                current.mode==inputs.voice_request.mode && current.action==simple::Action::Neutral;
            simple::Frame reply{simple::Type::ModeResult,0,5,{}};
            simple::write32(reply.payload.data(),inputs.voice_request.id);reply.payload[4]=applied?1:0;
            xQueueSend(uart_out_,&reply,0);
        }
        if(autonomous) {
            const auto state=core_.state();
            const bool online=core_.brain_connected(now) && (core_.brain_state().flags&(simple::kWifiReady|simple::kCloudReady))==(simple::kWifiReady|simple::kCloudReady);
            if(!online || !core_.fpga_connected(now) || state.generation!=auto_generation || state.mode!=simple::Mode::Ai ||
               !avoidance.renew(lease_now,auto_duty)) {
                autonomous=false;avoidance.cancel();core_.stop(simple::Reason::Stop);
            }
        }
        if (avoidance.active()) {
            if (!core_.fpga_connected(now)) {
                avoidance.cancel();
                core_.stop(simple::Reason::FpgaLost);
            } else {
                SearchSensors search;
                search.observations = ultrasonic_ranges();
                if (avoidance.phase() != FrontAvoidance::Phase::Forward) {
                    const auto rear = laser_reading();
                    const auto stillness = mpu_stillness();
                    if (rear.ack && rear.status == 0 && rear.started_us > 0)
                        search.rear_observation = {rear.mm, uint64_t(rear.started_us)};
                    search.gyro_at_us = stillness.sampled_us;
                    search.prior_quiet_us = stillness.prior_quiet_us;
                }
                const auto sensor_now = us();
                UltrasonicRanges ranges{};
                for (size_t i = 0; i < ranges.size(); ++i) {
                    const auto& sample = search.observations[i];
                    ranges[i] = guard_sample(sample.mm, int64_t(sample.at_us), sample.quality == RangeQuality::Measured,
                                              sensor_now);
                }
                const auto& rear = search.rear_observation;
                search.rear = guard_sample(rear.mm, int64_t(rear.at_us), rear.mm != 0, sensor_now);
                const auto action = avoidance.update(sensor_now, ranges, avoidance_zero_ack, last_spi_ack_us, search, clearance_mm, lease_now);
                if(autonomous) {
                    if(!avoidance.active() || !core_.ai({auto_generation,action,avoidance.duty(),100},now)) {
                        autonomous=false;avoidance.cancel();core_.stop(simple::Reason::Stop);
                    }
                } else core_.manual(action, avoidance.duty(), now, avoidance.boost_allowed());
            }
        }
        prioritize_ultrasonic(avoidance.phase() == FrontAvoidance::Phase::Forward ? UltrasonicSchedule::Priority::Front :
            avoidance.prioritizes_sides() ? UltrasonicSchedule::Priority::Sides : UltrasonicSchedule::Priority::Normal);
        avoidance_receives_samples_.store(avoidance.active(), std::memory_order_relaxed);
        core_.tick(now);
        const auto state=core_.state();
        const bool enable=core_.driver_enabled();
        ESP_ERROR_CHECK(gpio_set_level(kDriver,enable?1:0));
        const auto output_us=us();
        const auto tx=simple::encode_spi_command({++seq,state.left,state.right});simple::SpiBytes rx{};
        spi_transaction_t transaction{};transaction.length=256;transaction.rxlength=256;
        transaction.tx_buffer=tx.data();transaction.rx_buffer=rx.data();
        // Notifications may trigger another loop immediately after a transfer.
        // Keep the slave's minimum CS-high interval before starting a new frame.
        const uint64_t before_spi = us();
        if (last_spi_end_us && before_spi - last_spi_end_us < 4)
            esp_rom_delay_us(uint32_t(4 - (before_spi - last_spi_end_us)));
        const uint64_t started=us();
        const esp_err_t result=spi_device_polling_transmit(spi_,&transaction);
        last_spi_end_us = us();
        simple::SpiStatus received{};
        const bool frame_valid=result==ESP_OK && simple::decode_spi_status(rx,received);
        const bool valid=frame_valid && have_tx && received.applied_seq==last_tx;
        const uint64_t ack_us=valid ? us() : 0;
        if (valid) {
            last_spi_ack_us = ack_us;
            fpga = received;
            core_.fpga(received, ack_us / 1000);
        }
        if(state.generation!=armed_generation || state.mode!=simple::Mode::Manual ||
           state.action==simple::Action::Neutral) armed_probe=0;
        const bool ack_probe=valid && last_probe && last_probe==armed_probe &&
            last_probe_generation==state.generation;
        // A response acknowledges the PREVIOUS transfer. Two zero ACKs plus
        // measured GPIO10 LOW are required before the OTA task may touch flash.
        if(requested && valid && previous_zero && !state.left && !state.right) ++zero_acks;
        else zero_acks=0;
        if(requested) maintenance_ready_=zero_acks>=2 && gpio_get_level(kDriver)==0;
        avoidance_zero_ack = valid && previous_zero && !state.left && !state.right && !enable;
        previous_zero=!state.left && !state.right;
        // Publish one bounded snapshot; no formatting, socket write, flash or heap here.
        portENTER_CRITICAL(&mux_);
        snapshot_.car=core_.state();snapshot_.brain=core_.brain_state();snapshot_.fpga=fpga;
        snapshot_.maintenance=requested;snapshot_.driver_gpio=gpio_get_level(kDriver)!=0;
        snapshot_.startup=core_.startup_config();
        snapshot_.front_avoidance = avoidance.phase();
        snapshot_.autonomous=autonomous;
        snapshot_.clearance_mm = clearance_mm;
        snapshot_.blocked_ranges = avoidance.blocked_ranges();
        auto& hold=snapshot_.hold;
        if (inputs.source==Source::Manual && inputs.hold.count) {
            ++hold.consumed;
            hold.coalesced+=inputs.hold.count-1;
            hold.max_batch=std::max(hold.max_batch,inputs.hold.count);
            hold.last_batch=inputs.hold.count;
            hold.consume_seq=inputs.hold_seq;
            hold.consume_us=lease_now;
            hold.consume_rx_us=inputs.hold.last_us;
            hold.queue_us=lease_now>=inputs.hold.last_us ? lease_now-inputs.hold.last_us : 0;
            const auto oldest_age=lease_now>=inputs.hold.first_us ? lease_now-inputs.hold.first_us : 0;
            hold.max_queue_us=std::max(hold.max_queue_us,oldest_age);
        }
        if (previous_phase!=FrontAvoidance::Phase::LeaseExpired && avoidance.phase()==FrontAvoidance::Phase::LeaseExpired) {
            ++hold.expiry_count;
            hold.expiry_phase=previous_phase;
            hold.expiry_reason=avoidance.lease_failure();
            hold.expiry_previous_us=previous_hold_us;
            hold.expiry_first_us=renew_attempted ? inputs.hold.first_us : 0;
            hold.expiry_last_us=renew_attempted && inputs.hold.count ? inputs.hold.last_us : previous_hold_us;
            const auto boundary_gap=renew_attempted && previous_hold_us && inputs.hold.first_us>=previous_hold_us
                ? inputs.hold.first_us-previous_hold_us : 0;
            hold.expiry_gap_us=renew_attempted ? std::max(inputs.hold.max_gap_us,boundary_gap) : 0;
            hold.expiry_seq=renew_attempted ? inputs.hold_seq : consumed_hold_seq;
            hold.expiry_generation=renew_attempted ? inputs.drive_generation : consumed_hold_generation;
            hold.expiry_at_us=lease_now;
            hold.expiry_zero_us=!enable && !state.left && !state.right ? output_us : 0;
        }
        snapshot_.brain_connected=core_.brain_connected(now);
        if(!have_tx) ++snapshot_.spi_startup;
        else if(valid) {
            ++snapshot_.spi_ok;
            if(snapshot_.ack_left!=last_left || snapshot_.ack_right!=last_right) {
                snapshot_.ack_edge_us=ack_us;
                snapshot_.drive_to_ack_us=last_intent_us
                    ? uint32_t(std::min<uint64_t>(ack_us-last_intent_us,UINT32_MAX)) : 0;
            }
            snapshot_.ack_left=last_left;snapshot_.ack_right=last_right;
        }
        else {
            ++snapshot_.spi_errors;
            if(result!=ESP_OK) ++snapshot_.spi_io_errors;
            else if(!frame_valid) ++snapshot_.spi_frame_errors;
            else ++snapshot_.spi_ack_errors;
        }
        if(rejected) ++snapshot_.rejected;
        if(ack_probe) {
            snapshot_.probe_ack_token=last_probe;
            snapshot_.probe_ack_generation=last_probe_generation;
            snapshot_.probe_ack_us=ack_us;
            snapshot_.probe_ack_delay_us=uint32_t(std::min<uint64_t>(ack_us-last_probe_received_us,UINT32_MAX));
            armed_probe=0;
        }
        const auto input_time=inputs.stop?inputs.stop_us:inputs.command_us;
        if(input_time && !rejected && started>=input_time) {
            const auto delay=uint32_t(std::min<uint64_t>(started-input_time,UINT32_MAX));
            snapshot_.latency_us[snapshot_.latency_count%snapshot_.latency_us.size()]=delay;++snapshot_.latency_count;
            snapshot_.latency_max_us=std::max(snapshot_.latency_max_us,delay);
        }
        portEXIT_CRITICAL(&mux_);
        if(ack_probe) notify_web_probe();
        last_tx=seq;last_left=state.left;last_right=state.right;have_tx=true;
        last_intent_us=state.mode==simple::Mode::Manual && (state.left || state.right) ? intent_us : 0;
        last_probe=(state.left || state.right) ? armed_probe : 0;
        last_probe_generation=state.generation;last_probe_received_us=probe_received_us;
    }
}
void Runtime::uart_loop() {
    simple::UartParser parser;simple::Frame incoming,outgoing;uint16_t seq=0;uint64_t next=0;uint32_t published_generation=0;
    std::array<uint8_t,256> input{};std::array<uint8_t,simple::kMaxFrame> output{};
    for(;;) {
        uart_event_t event{};
        if(xQueueReceive(uart_events_,&event,pdMS_TO_TICKS(5))==pdTRUE && event.type!=UART_DATA) {
            portENTER_CRITICAL(&mux_);++snapshot_.uart_errors;portEXIT_CRITICAL(&mux_);
            if(event.type==UART_FIFO_OVF || event.type==UART_BUFFER_FULL) { uart_flush_input(kUart);parser.reset(); }
        }
        int got=0;const uint32_t parse_errors_before=parser.errors();
        do {
            got=uart_read_bytes(kUart,input.data(),input.size(),0);
            for(int i=0;i<got;++i) if(parser.push(input[size_t(i)],incoming)) accept(incoming);
        } while(got>0);
        const auto s=snapshot();
        if(us()/1000>=next || s.car.generation!=published_generation) {
            outgoing=simple::make_motion_state(++seq,s.car);
            const auto length=simple::encode_uart(outgoing,output.data(),output.size());
            if(uart_write_bytes(kUart,output.data(),length)!=int(length)) { portENTER_CRITICAL(&mux_);++snapshot_.uart_tx_errors;portEXIT_CRITICAL(&mux_); }
            next=us()/1000+200;
            published_generation=s.car.generation;
        }
        if(xQueueReceive(uart_out_,&outgoing,0)==pdTRUE) {
            outgoing.seq=++seq;const auto length=simple::encode_uart(outgoing,output.data(),output.size());
            const int sent=uart_write_bytes(kUart,output.data(),length);
            if(sent!=int(length)) { portENTER_CRITICAL(&mux_);++snapshot_.uart_tx_errors;portEXIT_CRITICAL(&mux_); }
            std::fill(outgoing.payload.begin(),outgoing.payload.end(),0); // credentials never printed
            std::fill(output.begin(),output.end(),0);
        }
        portENTER_CRITICAL(&mux_);snapshot_.uart_errors+=parser.errors()-parse_errors_before;portEXIT_CRITICAL(&mux_);
    }
}
void Runtime::log_loop() {
    uint32_t generation=0,period=0;int16_t left=0,right=0;bool linked=false;
    led_strip_handle_t observer{};
    led_strip_config_t led{};led.strip_gpio_num=48;led.max_leds=1;
    led.led_model=LED_MODEL_WS2812;led.color_component_format=LED_STRIP_COLOR_COMPONENT_FMT_GRB;
    led_strip_rmt_config_t rmt{};rmt.clk_src=RMT_CLK_SRC_DEFAULT;rmt.resolution_hz=10000000;
    if(led_strip_new_rmt_device(&led,&rmt,&observer)!=ESP_OK) observer=nullptr;
    int observed=-1;
    for(;;) {
        vTaskDelay(pdMS_TO_TICKS(500));const auto s=snapshot();
        const int color=s.car.fpga_link?1:0;
        if(observer && color!=observed) {
            auto err=led_strip_set_pixel(observer,0,0,color?8:0,color?0:8);
            if(err==ESP_OK) err=led_strip_refresh(observer);
            if(err==ESP_OK) observed=color;
        }
        if(s.car.generation!=generation || s.car.left!=left || s.car.right!=right || linked!=s.car.fpga_link || ++period>=10) {
            ESP_LOGI("simple_motion","mode=%s gen=%" PRIu32 " action=%s duty=%d/%d spi=%d ack=%u reason=%s maintenance=%d driver_gpio=%d rx=%" PRIu32 " uart_err=%" PRIu32 " spi_err=%" PRIu32,
                s.car.mode==simple::Mode::Manual?"Manual":"AI",s.car.generation,simple::action_name(s.car.action),s.car.left,s.car.right,s.car.fpga_link,s.car.applied_seq,
                simple::reason_name(s.car.reason),s.maintenance,s.driver_gpio,s.uart_rx,s.uart_errors,s.spi_errors);
            // All sorting/formatting stays in this background observer, never in control_loop.
            auto samples=s.latency_us;const size_t count=std::min<size_t>(s.latency_count,samples.size());
            std::sort(samples.begin(),samples.begin()+count);
            const auto percentile=[&](unsigned p){return count?samples[(count*p+99)/100-1]:0;};
            ESP_LOGI("simple_diag","samples=%" PRIu32 " window=%u submit_us_p50=%" PRIu32 " p95=%" PRIu32 " p99=%" PRIu32 " max=%" PRIu32 " heap=%" PRIu32 " spi_io=%" PRIu32 " frame=%" PRIu32 " ack=%" PRIu32 " startup=%" PRIu32,
                s.latency_count,unsigned(count),percentile(50),percentile(95),percentile(99),s.latency_max_us,esp_get_free_heap_size(),
                s.spi_io_errors,s.spi_frame_errors,s.spi_ack_errors,s.spi_startup);
            generation=s.car.generation;left=s.car.left;right=s.car.right;linked=s.car.fpga_link;period=0;
        }
    }
}
} // namespace motion
