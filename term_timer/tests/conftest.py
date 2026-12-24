"""
Silence the tests, before term_timer loads the config of the user.

A test about the sounds asks for the audio mode itself, on a fake device.
"""
import os

os.environ['TERM_TIMER_SOUND'] = 'off'
