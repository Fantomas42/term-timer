# Supported smart cubes

Term Timer drives Bluetooth cubes through four protocols: GAN Gen2, Gen3 and
Gen4, and MoYu. It talks to the cube directly over Bluetooth, without a phone,
a browser or a vendor application in between. Four cubes have been used for
real solves; the other models listed here share one of these protocols, but
nobody has confirmed them yet.

- [Supported models](#supported-models)
- [Features by driver](#features-by-driver)
- [What it changes for you](#what-it-changes-for-you)
- [Measured on real cubes](#measured-on-real-cubes)
- [Known limits](#known-limits)
- [Check your cube](#check-your-cube)

## Supported models

### Tested

| Model | Advertised name | Driver | Gyroscope |
|---|---|---|---|
| GAN12 ui FreePlay | `GAN12uiFp-…` | Gen2 | yes |
| GAN i carry 2 | `GANicV2S_…` | Gen3 | no |
| GAN i4 | `GANi4_…` | Gen4 | yes |
| MoYu WeiLong v10 AI | `WCU_MY32_…` | MoYu | yes |

### Expected, not tested

These models should work with the driver given, but none has been tried. A dash
means that the name is not known for certain.

| Model | Advertised name | Driver | Status |
|---|---|---|---|
| GAN12 ui | `GAN12ui…` | Gen2 | expected |
| GAN mini ui FreePlay | `GANminiuiFP-…` | Gen2 | expected |
| GAN i carry S | `GANicS-…` | Gen2 | expected |
| GAN356 i play, i play 2 | – | Gen2 | expected |
| GAN356 i, GAN356 i2, GAN i3 | – | Gen2 | uncertain |
| MG3 AI | – | Gen2 | expected |
| XES | – | Gen2 | expected |
| MoYu AI 2023 | `AiCube…` | Gen2 | expected |
| GAN12 ui Maglev | `GAN12uiM_…`, `GAN12uiM2_…` | Gen4 | expected |
| GAN12 ui FreePlay 2 | `GAN12uiFP2-…` | Gen4 | expected |
| GAN12 ui SP | `GAN12i_…` | Gen4 | expected |
| GAN14 ui | – | Gen4 | expected |
| GAN16 ui | – | Gen4 | expected |
| GAN i3 (v2) | `GANi3v2_…` | Gen4 | expected |
| GAN i carry 4 | `GANi4v2_…`, `GANic4_…` | Gen4 | expected |
| GAN i carry E | `GANicE_…`, `GANicE2_…` | Gen4 | expected, no gyroscope |

### Not supported

- **GAN 2x2** (GAN251): it shows up in a scan, but cannot be used.
- **Other MoYu cubes**, those advertised as `WCU_MY33…` included.
- **Any other brand.**

The driver is chosen from the Bluetooth service of the cube, not from its name.
If you own a cube that is not in the *Tested* table, the output of `bt-info` in
an [issue](https://github.com/Fantomas42/term-timer/issues) is welcome, whether
it works or not. Remove the address of your cube from it first.

## Features by driver

| | Gen2 | Gen3 | Gen4 | MoYu |
|---|---|---|---|---|
| Moves, live | yes | yes | yes | yes |
| Cube state | yes | yes | yes | yes |
| Previous moves repeated in each message | 6 | none | none | 4 |
| Older lost moves requested from the cube | yes | yes | yes | no, not in the protocol |
| Several messages in one notification | – | yes | yes | – |
| Checksum | no | marks the end of the messages | verified, a mismatch is logged | no |
| Gyroscope | yes | no | yes, except GAN i carry E | yes |
| Angular velocity | yes | no | always zero on the GAN i4 | no |
| Gyroscope switched off in the cube | no | – | GAN i4 only | yes |
| Battery level | yes | yes | yes | yes |
| Charging state | yes | no | no | no |
| Reset (`term-timer reset`) | yes | yes, confirmed by the cube | yes, confirmed by the cube | yes |
| Hardware and software versions | yes | yes | yes | yes |

## What it changes for you

- **Lost moves are recovered.** Moves are numbered by the cube. When one is
  missing, Term Timer finds it in the next message or, on a GAN cube, asks for
  it again, so that the reconstruction stays complete.
- **An unused gyroscope is switched off** in the cube itself, on the GAN i4 and
  the MoYu. On the others its samples are ignored.
- **Solves are timed by your computer**, never by the clock of the cube, which
  can drift by more than one percent.
- **A message that cannot be read does not end the session.** It is written to
  the log and the next one is read.
- **A lost connection is reported**, instead of leaving a timer that no longer
  hears the cube.

## Measured on real cubes

Taken from the logs of everyday sessions, between 2026-08-01 and 2026-12-29.

| | GAN12 ui FreePlay | GAN i carry 2 | GAN i4 | MoYu WeiLong v10 AI |
|---|---|---|---|---|
| Sessions | 180 | 24 | 163 | 12 |
| Moves | 38,852 | 1,285 | 32,889 | 1,241 |
| Connections lost, per 100 sessions | 3 | 67 | 0 | 17 |
| Median time to connect | 1.7 s | 7.8 s | 2.2 s | 6.8 s |
| Gyroscope samples per second | 24 | – | 11 | 22 |
| Clock of the cube | 0.70 % slow | 1.7 % fast | 0.01 % fast | not enough data |

One cube of each model was measured, with a single computer. The GAN i carry 2
and the MoYu were used on three and four days only, and the clock of the GAN
i carry 2 comes from two sessions: read their columns as a first indication,
not as a verdict on the model.

## Known limits

- **GAN i carry 2**: the connection dropped often in our sessions. The cause is
  not known.
- **MoYu**: each message repeats the four previous moves. Beyond that, a lost
  move is lost for good, and the reconstruction of the solve is incomplete.
- **GAN**: when the missing moves cannot be recovered, Term Timer closes the
  connection rather than record a wrong solve.
- **Gyroscope axes** were checked against real recordings on Gen2 and on the
  GAN i4. They are assumed to be the same on the MoYu. To check a cube, see
  [Check your cube](GYROSCOPE.md#check-your-cube) in the page of the gyroscope.
- **GAN i4**: its gyroscope tells the hold eleven times a second. A turn and
  back faster than that may be missed.
- **The face in front is not measured** by any gyroscope: it is supposed to be
  the usual one, until a scramble done as shown proves it. See
  [How the hold is found](GYROSCOPE.md#how-the-hold-is-found).

## Check your cube

Turn a face to wake the cube up, close any application already connected to it,
then run:

```bash
bt-info                     # find the cube, print what it says of itself
term-timer solve -b auto    # start a session with any cube found
```

To keep your cube in the configuration, see
[Smart cube integration](../README.md#smart-cube-integration-the-good-stuff).
