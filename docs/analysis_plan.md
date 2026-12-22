# Analysis extension and compatibility boundary

1. Baseline on Python 3.12.3 included 141 passing tests, 1,063 simulator comparisons, browser script syntax, the local Studio homepage, readiness and planar physics endpoints.
2. Build the numerical layer independently of the web process. Test invariants, frames and perturbations first.
3. Couple configurable vehicles, controls and resource state. Check event localization and mass bookkeeping.
4. Run bounded seeded campaigns behind the existing Studio guards. Write local owner-scoped evidence independently of gameplay saves.
5. Compare results to analytical solutions and external samples. Bind inputs, software, checks and outputs into auditable evidence.
6. Exercise strict interchange profiles and loopback GNC transports independently of the trainer.
7. Expose the analysis workspace, review downloads, document scope and rerun regressions.

Keep MissionSpec, planar-3.0, /api/physics, training reports, checkpoint, legacy simulator, ROS and CommandCode unchanged. Copy only disclosed settings into a versioned analysis request. Results never award XP, change gameplay or grant a license. Studio already limits JSON to 64 KiB and assigns an owner. The extension must also authorize every private read and WebSocket connection. The existing Redis queue owns training sessions, so CPU analysis gets a separate bounded executor with explicit restart semantics.
