# Long Test and upstream a0672fb0

Review checkpoint for the 52 upstream commits. Keep these files on the review branch. They are not a runnable integration or a release.

| Input | Commit |
|---|---|
| Test source | 2a0fe6233f253872ed92aef6f9de11ed70609638 |
| Carrot upstream | a0672fb0132e7c682a9faa3457e0d7cdf0ef5fb6 |
| Common ancestor | 8adce924a8968d26c94d5cb555c18420a6b15082 |

## Resolved files

An isolated Git merge reported 15 conflicts. The adjacent patch records nine resolved files relative to the Test source, including the generated Web assets. Two more resolutions retain the Test versions of the MICI HUD renderer and server services/params.py unchanged. The latter preserves the forced-offroad session exclusions and the research backup exclusion. The 11 expected result blobs are in resolved-blobs.txt. A fresh index based on the Test source reproduced all 11 blobs. Verify all three input versions again if either branch changes.

These resolutions belong only inside review of the complete upstream change. The Web and settings files refer to new upstream dependencies. Applying them alone to Test would advertise an unavailable feature. The research option defaults to off. The local summary endpoint also rechecks consent, driving state and all three forced-offroad flags before returning data. The proposed translations and catalog tests retain the Test-specific settings.

## Outstanding review

- openpilot/cereal/log.capnp has conflicting field 68 definitions. In independent processes using the unmodified schemas, the official parallaxSteeringActive and the Test modelCurveCenteringEnabled both occupy boolean slot 717. True and false round trips in either direction reproduced cross-interpretation. Test also reserves a text field at ordinal 68. No schema change has been applied.
- openpilot/selfdrive/controls/controlsd.py needs review of Parallax selection and the IONIQ 5 curve centering lifecycle and published state.
- openpilot/selfdrive/controls/lib/longitudinal_planner.py and longitudinal_mpc_lib/long_mpc.py need joint review of queue following, lead forecasts and curve limits. Review the Safe-mode response change too. The upstream diff removes the existing cap of 3.

## Offline evidence

- On the pinned upstream alone, 579 tests passed for Parallax, NOO, signed selection, research, queue following, lead entry, lane changes and signal display.
- The combined test fixture passed 56 publication tests against the upstream implementation and schema. This does not establish combined controller behavior.
- Isolated Web, settings, summary and packaging modules passed 93 Python checks against the Test schema. Web assets rebuilt identically. The Web suite passed 945 tests with the corrected NAVI label assertion. The unchanged Test label assertion had failed on both the base and the candidate.
- The complete combined controller cannot build while the four conflicts remain open. No vehicle, firmware, device or road tests were performed.
