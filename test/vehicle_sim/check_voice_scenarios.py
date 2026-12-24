"""Exercise decoded voice moves in the existing 2D lab, without hardware."""
import asyncio
import contextlib
import math
from server import Lab


async def main():
    lab = Lab()
    lab.obstacles = []
    task = asyncio.create_task(lab.ticker())
    try:
        await asyncio.sleep(.15)
        for action in range(1, 11):
            lab.event(3, 2)
            lab.pose = [1.5, 1.5, 0.0]
            lab.wheels = [0.0, 0.0]
            lab.event(2, 1)
            generation = lab.state()['generation']
            assert lab.event(7, action, 69, 3000, generation), (action, lab.state())
            await asyncio.sleep(.4)
            assert lab.output[4] and (lab.output[2] or lab.output[3]), (action, list(lab.output), lab.state())
            assert math.hypot(lab.pose[0]-1.5, lab.pose[1]-1.5) > .001 or abs(lab.pose[2]) > .001, (action, lab.pose)
            print(f'PASS direction {action}', flush=True)
        lab.event(3, 2)
        lab.pose = [1.2, 1.5, 0]
        lab.event(2, 1)
        assert lab.event(7, 1, 69, 3000, lab.state()['generation'])
        await asyncio.sleep(2.8)
        assert lab.output[4] and (lab.output[2] or lab.output[3]), 'default ended early'
        await asyncio.sleep(.4)
        assert not lab.output[4] or not (lab.output[2] or lab.output[3]), 'default did not stop'
        print('PASS default 3s and stop', flush=True)
        lab.event(2, 1)
        assert not lab.event(7, 1, 69, 11000, lab.state()['generation']), 'accepted 11s'
        assert lab.event(7, 3, 69, 10000, lab.state()['generation'])
        await asyncio.sleep(9.7)
        assert lab.output[4] and (lab.output[2] or lab.output[3]), '10s ended early'
        await asyncio.sleep(.6)
        assert not lab.output[4] or not (lab.output[2] or lab.output[3]), '10s did not stop'
        print('PASS 10s and rejected 11s', flush=True)
        for failure in ('stop', 'cloud', 'spi'):
            lab.flags = 3
            lab.faults['spi'] = False
            await asyncio.sleep(.15)
            lab.event(2, 1)
            assert lab.event(7, 1, 69, 10000, lab.state()['generation'])
            await asyncio.sleep(.15)
            if failure == 'stop':
                lab.event(3, 2)
            elif failure == 'cloud':
                lab.flags = 1
            else:
                lab.faults['spi'] = True
            await asyncio.sleep(.7)
            assert not lab.output[4] or not (lab.output[2] or lab.output[3]), (failure, list(lab.output))
            lab.flags = 3
            lab.faults['spi'] = False
            await asyncio.sleep(.2)
            assert not lab.output[4] or not (lab.output[2] or lab.output[3]), (failure, 'replayed')
            print(f'PASS {failure} interruption and no replay', flush=True)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        lab.reflex.dll.avoid_destroy(lab.fixture)


if __name__ == '__main__':
    asyncio.run(main())
