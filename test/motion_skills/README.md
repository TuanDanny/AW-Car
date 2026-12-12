# Motion Skills V1.4 review tests

The actual ESP Runtime feeds a read-only ReviewBridge. This native test checks
the same bridge with real acquisition timestamps, missing/invalid readings,
previous-frame ACK, STBY readback and six blocked start requests. No hardware.
Run python -m unittest discover -s test -p test_motion_skills_review.py.
