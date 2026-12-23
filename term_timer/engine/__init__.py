"""
Rules of an attempt, shared by the daemon and the arena.

Nothing in this package reads a clock, a file or a socket, nor draws on
a screen: it is given what happened, and answers with events. What it
may not do itself, drawing a scramble or writing a solve, it demands
from whoever hosts it.
"""
