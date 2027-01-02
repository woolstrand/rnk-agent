# 2027-01-02: finding a floor mirror and seeing myself

Task: find a mirror in the living room and look at myself. Driven by hand
(Claude via the REST API, overlay snapshots), precise profile, speed 0.4-0.6.
About 20 moves; no contact.

## What the mirror looks like from the robot

A tall black-framed mirror leaning against the side of the short wall by
the kitchen doorway, facing along the back wall (toward the vacuum dock).

- From the middle of the room (01, 3 m) it is a thin black strip with a
  white band: seen almost edge-on, it reflects a white wall and reads as a
  wall panel or picture frame. Two camera sweeps did not flag it.
- It gives itself away by **showing an object a second time** (02, 03):
  the vacuum dock appears both on the wall and inside the black frame,
  at a different angle.
- Leaning mirrors are tilted back, so the reflection shows the floor and
  low objects well even from the robot's 20 cm camera height.

## Getting in front of it

You only see yourself on the mirror's normal. What worked:

1. Find an object you can identify both directly and in the mirror (the
   vacuum dock).
2. From your position P, the mirror M and that object D: the mirror's
   normal at M bisects the directions M->P and M->D. Stand on the bisector,
   roughly as far from M as you are now, and face M.
3. Estimate P, M and D from the overlay's angle scale and rough distances.
   One correction (42 cm back, 31 cm toward the wall, turn 69 deg) put the
   robot in the mirror (04).

Approaching the mirror head-on, or driving "in front of it" by guessing its
orientation from the edge-on view, failed twice. The second attempt drove
past the wall corner into the kitchen.

## What I look like (04)

Low flat rounded wooden deck. On it is a frame of silver perforated metal
angle brackets holding the electronics: a board with a green LED,
red/orange/yellow wires and the battery plug. The white dome pan-tilt camera
sits on top. Black drive wheels at the deck's sides, a small swivel caster
with a grey tyre at the front. Camera height is about a child's ankle.

## Gotcha (hand-driven scripts only)

The camera's `moving` flag is always false, even mid-pan. It pans at about
0.17 units/s (~31 deg/s): 90 deg takes ~3 s, 180 deg ~6 s. Snapshots taken
on a timer after a big pan came out mid-move, and a turn computed from the
*commanded* pan missed by ~150 deg. The overlay is drawn from the pan
measured at snapshot time, so its angle scale stayed right. The agent loop
already waits for the pan to arrive (`PlatformClient.wait_until_camera_idle`).
