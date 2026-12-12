# Motion Skills V1.4 — firmware review

U19 0°, U20 +40°, U21 -40° confirmed mounting axes. Beam width is nominal,
rear installation, sensor offsets, chassis dimensions and blind spots unverified.
All six skills share SkillManager, Feedback, SafetySupervisor and Drive.
RuntimeAdapter consumes acquisition timestamps and preceding-frame SPI ACK.
ReviewBridge is read-only: no authority, no PWM route, no auto-start. Hardware
has one unsigned encoder OUT; signed dual counts, gyro axis/bias, coast and
coverage must be qualified before adding an exclusive actuator lease.

Legacy Manual/AI and reflex keep their existing policies. The review JSON does
not certify safety of legacy driving. Missing, stale or failed samples are not
proof of clearance. The review build does not implement an autonomous command
endpoint. No flash performed.
