# Private 1v1 playtest

Run this Windows playtest with Python 3.10 or later and an installed ReStreet base game. From this directory, pass the installation folder and a dedicated directory for the copied binaries, disposable saves and logs.

```powershell
python -B .\probe.py 'F:\Games\ReStreet Mod Switcher\ReStreet Mod Switcher-v3' --loopback-1v1 --scratch-dir 'E:\Temp\restreet-1v1-test'
```

The local test launches a host and a guest on one PC and uses loopback for the test services. Once both windows show Match Setup, confirm Kick-Off in each with `J`, `Enter` or `A` on a controller. Play to full time and compare the final score on both windows. Close a test window to end the run. `--seconds` sets an optional time limit.

The probe reports whether both clients confirmed the peer connection. Record the final score and whether both clients reached the post-match screen separately.

## Test a modded match

Pass `--game-data` with the mod profile's `Game` folder. Both disposable clients load that folder, while the probe still gets the executables from the base installation. Omit the option for Vanilla. The local test uses the default World Tour line-ups.

## Latest local result

On 2026-12-05, two clients on the same Windows PC played a full Fives match at Venice Canal using the local test service. Both showed 5–3 at half time and 6–7 at full time. Both opened the post-match screen and showed the same team totals for shots, possession, passes, beats and pannas.

A second full match used the Street 2026 profile version 1.0.2 on both clients. Both reported 5–3 at full time with the default World Tour line-ups.

## Test P2P rooms from the launcher

Build the Windows launcher on this branch. Start the catalogue in a dedicated terminal.

```powershell
python -B .\rooms.py
```

Set `RESTREET_P2P_ROOMS_URL` to `http://127.0.0.1:29815` in the process that opens the test launcher. Test with separate launcher folders, separate copies of the game executable and separate local player keys.

In Matches, choose Official, P2P or Competitive. The P2P catalogue lists only rooms for the selected profile and version. Public matches allow joining without a password. Private matches show a lock and check the password before opening the team picker. The mod picker reads teams from the active game profile.

The catalogue keeps temporary rooms in memory. It accepts Vanilla and mod profiles with an installed version. A full P2P room shows its two players and selected teams. Internet gameplay routing is still in development.

## Start a game from a full local room

Run the catalogue with the Windows installation and a dedicated scratch directory.

```powershell
python -B .\rooms.py --playtest-install 'F:\Games\ReStreet Mod Switcher\ReStreet Mod Switcher-v3' --scratch-dir 'E:\Temp\restreet-local-rooms'
```

Connect two disposable launchers to this loopback catalogue with the same profile and version. Fill a room and choose **Play locally** as the host. Both game windows open on the PC running the catalogue. The match uses the room's mode, stadium and per-player team IDs. Confirm Kick-Off in both games. Closing a game window ends the run. Leaving the room also stops the local run.

The launcher shows the ReStreet Mod Switcher wordmark on the Official and local P2P loading tickets. The separate in-game ticket is drawn by the supplied native runtime.

Tested from full rooms on 2026-12-06 using the installation above. Each pair reached gameplay on both clients.

- Street 2026 1.0.2 — FC Barcelona 26 (111144) vs Real Madrid 26 (697).
- Classic 0.1.0 — Benfica (110832) vs FC Porto (1853).
- Vanilla — Portugal (1354) vs Brazil (1370).

On 2026-12-06 the compiled launcher created and removed a Street 2026 1.0.2 room over the local service. The room stayed open while the player viewed the Competitive tab. A separate browser playtest checked the private-room password prompt, an incorrect password, the mod team picker, joining and leaving, and switching between Official, P2P and Competitive. The Competitive server was not needed for this navigation test.

## Private two-PC playtest

See [the private two-PC playtest instructions](FRIEND-TEST.md) and [the transport implementation and validation notes](MULTIPLAYER.md) for direct LAN/IP/VPN testing and the optional Cloudflare tunnel.

## Checks for an Internet beta

- Implement room creation and joining by code for two players on different networks, independently of the official game servers.
- Play a full match over a direct connection and a full match over a relay. Compare match clocks and final scores on both machines.
- Verify that an invalid or expired code displays an error, a player leaving returns the other player to the menu, and the same players can create a fresh room.
