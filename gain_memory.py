"""Learn starting gains for one receiver, separate from manual gain and Freeview."""
import hashlib
import json
import logging
import os
import tempfile

LIMIT = 512
STABLE_BLOCKS = 48  # ~1.5 s of settled analogue samples, possibly over several visits


def profile_key(plan):
    # A large bank may span several physical tunings. Ignore the order, labels,
    # empty slots, fine tuning and DAB service ID. Keep AM and FM distinct.
    channels = sorted(ch[:2] for ch in plan if ch)
    digest = hashlib.sha256(json.dumps(channels).encode()).hexdigest()[:16]
    return f'{channels[0][1]}-{channels[0][0]}-{channels[-1][0]}-{digest}'


class GainHistory:
    """Owned by one capture. Only the background writer accesses disk after load."""
    def __init__(self, data, device):
        suffix = hashlib.sha256(device.encode()).hexdigest()[:16]
        self.path = data / f'radio-gain-{suffix}.json'
        self.recent = {}
        self.saved = {}
        try:
            if self.path.stat().st_size > 128*1024:
                return
            values = json.loads(self.path.read_bytes())
            if isinstance(values,dict):
                self.saved = {key:v for key,v in list(values.items())[-LIMIT:]
                              if len(key)<100 and type(v) in (float,int) and -20<=v<=80}
        except FileNotFoundError:
            pass
        except (OSError,ValueError,RecursionError):
            logging.warning('Ignoring unavailable radio gain history')

    def restore(self, control, plan):
        if control.manual is not None or not control.gains or not (control.protect or control.digital):
            return
        key = profile_key(plan)
        control.profile_key = key
        control.stable = 0
        gain = self.saved.get(key)
        if key in self.recent and not control.digital:
            gain,control.quiet,control.stable = self.recent[key]
        if gain in control.gains:
            # This is a starting point only. Leave the live overload detector,
            # quiet-signal recovery and DAB input-level calibration enabled.
            control.setting = gain

    def observe(self, control, submit, *, changed=False, decoded=False):
        key = control.profile_key
        if not key or control.setting == 'auto':
            return
        if control.digital:
            if not decoded:
                return
        else:
            # Never promote a transition, clipping, or the low intermediate
            # gain steps that will rise after 96 quiet blocks.
            if changed or control.overloaded or (control.quiet and control.setting<control.nearest(control.ceiling)):
                control.stable = 0
            else:
                control.stable = min(STABLE_BLOCKS,control.stable+1)
            # A quiet scan window can be as short as nine blocks. Resume its
            # recovery on the next visit without guessing the gain for others.
            if key not in self.recent and len(self.recent)>=LIMIT:
                self.recent.pop(next(iter(self.recent)))
            self.recent[key] = control.setting,control.quiet,control.stable
            if control.stable<STABLE_BLOCKS:
                return
        gain = float(control.setting)
        if self.saved.get(key)==gain:
            return
        self.saved.pop(key,None)
        self.saved[key] = gain
        if len(self.saved)>LIMIT:
            self.saved.pop(next(iter(self.saved)))
        submit(self.write, self.saved.copy())

    def write(self, values):
        temp = None
        try:
            with tempfile.NamedTemporaryFile('w',dir=self.path.parent,delete=False) as out:
                temp = out.name
                json.dump(values,out,allow_nan=False)
            os.replace(temp,self.path)
        except (OSError,ValueError):
            logging.warning('Could not store radio gain history')
            if temp:
                try:
                    os.unlink(temp)
                except OSError:
                    pass
