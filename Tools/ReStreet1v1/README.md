# Private 1v1 playtest

Run this Windows playtest with Python 3.10 or later and an installed ReStreet base game. From this directory, pass the installation folder and a dedicated directory for the copied binaries, disposable saves and logs.

```powershell
python -B .\probe.py 'F:\Games\ReStreet Mod Switcher\ReStreet Mod Switcher-v3' --loopback-1v1 --scratch-dir 'E:\Temp\restreet-1v1-test'
```

The local test launches a host and a guest on one PC and uses loopback for the test services. Once both windows show Match Setup, confirm Kick-Off in each with `J`, `Enter` or `A` on a controller. Play to full time and compare the final score on both windows. Close a test window to end the run. `--seconds` sets an optional time limit.

The probe reports whether both clients confirmed the peer connection. Record the final score and whether both clients reached the post-match screen separately.

## Latest local result

On 2026-12-05, two clients on the same Windows PC played a full Fives match at Venice Canal using the local test service. Both showed 5–3 at half time and 6–7 at full time. Both opened the post-match screen and showed the same team totals for shots, possession, passes, beats and pannas.

## Checks for an Internet beta

- Implement room creation and joining by code for two players on different networks, independently of the official game servers.
- Play a full match over a direct connection and a full match over a relay. Compare match clocks and final scores on both machines.
- Verify that an invalid or expired code displays an error, a player leaving returns the other player to the menu, and the same players can create a fresh room.
