# Recomp Achievements

ReStreet uses the original FIFA Street Xbox 360 achievements (title ID `4541097B`). ReXGlue reads their metadata from the game and persists unlocks in `achievements/4541097B.toml` under the selected user-data directory.

The runtime patch in [patches/rexglue-recomp-achievements.patch](../patches/rexglue-recomp-achievements.patch) forwards native achievement definitions, new unlocks, earlier unlocks and save-load notifications to RecompLauncher. The port keeps its own achievements working outside a launcher session. When connected, the SDK also handles reconnection and the launcher's request to silence local achievement notifications.

Vanilla can earn Ranked achievements subject to RecompLauncher's session and save checks. Mod profiles can alter gameplay and are flagged as Casual when using the SDK connection. The launchers also save `AchievementsCasual` in their managed settings for the catalog's `voids` rule, so the file-watching integration can apply the same restriction at session start.

## Catalog setup

The ReStreet Mod Switcher catalog entry has a native Xbox 360 set of 26 offline achievements. Online-only IDs `14`, `27`–`33` are excluded; they require Street Seasons, online World Tour, online cups or EA's video and friend services. World Tour's initial map and first three stages are progression achievements, and the final world championship is the win condition. This makes Beaten and Mastered attainable offline while the multiplayer port is under development. The catalog list includes the `AchievementsCasual` void. The [developer hub](https://recompstore.com/hub) accepted [recomp-achievements.json](recomp-achievements.json) for live testers on December 21, 2026, subject to the store's usual list review. The normal `recomplauncher.json` provides the game input, start command and save folder.

When online play ships, review the currently excluded IDs against the features that actually work in the port. Online-only achievements must remain outside the requirements for offline mastery.

## Build and verification

RecompLauncher's documented native file watcher supports the existing ReXGlue runtime without the SDK bridge. To add direct SDK reporting in a future base release, follow the [ReXGlue preparation instructions](BUILDING.md#prepare-rexglue), rebuild all graphics and CPU variants from the source matching the base, and update the verified backend hashes and base package integrity manifest. The current portable switcher downloads the existing Deck-derived base, whose matching runtime source and complete Windows C++ toolchain are not present in this workspace.

Initial integration validation: the patch applies after the existing ReXGlue patch at the pinned revision. Both launcher projects compile. The bridge compiled with the pinned SDK and ReXGlue achievement API headers in a Windows named-pipe test using a simulated achievement manager. The test received the native list, an earlier unlock, a new unlock, a save-load message and the modded-session Casual flag, and verified quiet notifications. A full runtime and gameplay build still needs validation.

Existing runtime validation: on December 21, 2026, RecompLauncher detected the original game title `4541097B` from the installed game, read the player's existing ReXGlue unlock file, imported five authentic earlier achievements as Casual and synced all five. This confirms compatibility with the current runtime through RecompLauncher's native file watcher, independently of the SDK bridge. In an existing installation registered without Easy Setup, the switcher can use its existing `Binaries` and `Game` while the managed save path remains under `recompdata/saves`.

Both Direct3D 12 and Vulkan reached the real game after starting the newly compiled switcher with managed data. Direct3D 12 used a prepared base layout; Vulkan used an existing installation layout. Both loaded 34 native achievement definitions and wrote game saves under the isolated `recompdata/saves` directory. The test did not earn a new achievement. The local RecompLauncher subsequently fetched the updated 26-achievement catalogue and retained all five synced unlocks. Its file watcher can remember an older save folder, so installations that move saves may need to select the current achievement folder in the launcher once the game writes its unlock file. Linux launcher compilation and regression checks were prepared, but physical Steam Deck gameplay remains untested.

Remaining validation for the future native SDK runtime and the current file-watching integration:

1. Launch the rebuilt game directly with `RL_ACH_TEST=1` and verify the SDK log reports a previously saved unlock as earlier, a fresh unlock with the original ID, and a save load.
2. Launch from a RecompLauncher development build and inspect the session messages (`hello`, `native_list`, `native`, `save_loaded`). Verify the launcher shows a single notification, the native save still persists and a relaunch does not award previously earned achievements as Ranked.
3. Check both graphics backends, both CPU variants if shipped, and Vanilla and mod profiles. Modded sessions should report `casual` before their unlocks.
4. On Linux/Steam Deck the runtime executes under Proton. Verify the RecompLauncher file-watching fallback against the managed save root; the Windows SDK's named-pipe transport and the Linux launcher's Unix socket require validation under Proton before claiming real-time bridge support there.
5. Verify the updated list shows 26 achievements and the `AchievementsCasual` void is applied to modded sessions after the new switcher build is distributed.

Reference: [Recomp Achievements native integration guide](https://github.com/elripalda/RecompAchievements/blob/3b95f14d195a56e24cc12608d52b408398bd561a/docs/adding-it.md).
