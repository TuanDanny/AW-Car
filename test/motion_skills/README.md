# Motion Skills V1.4 review tests

The actual ESP Runtime feeds a read-only ReviewBridge. This native test checks
the same bridge with real acquisition timestamps, missing/invalid readings,
previous-frame ACK, STBY readback, 0/+45/-45 degree axes and six blocked
start requests. The independent ACK cases inject an invalid response,
failed transfer and wrong applied_seq, verify epoch/zero-streak reset and
recovery, then repeat each between two ticks of a running or stopping
RuntimeAdapter with synthetic calibration. An ACK recovered before tick must
still cause Fault/AckLost, zero PWM, no confirmed stop and no automatic resume.
Synthetic calibration is for host tests only. No hardware or geometry-world
simulation is performed by this test.
Run python -m unittest discover -s test -p test_motion_skills_review.py.
