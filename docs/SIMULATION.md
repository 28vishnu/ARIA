# Simulation framework

`core/simulation.py`: pure Python, deterministic (`seed=`), no heavy dependencies. Run with `/simulate <model> key=value ...`
(`/simulate list`). Each model is a plugin: parameters with units and valid ranges, assumptions, a validity statement and a run function.

Built-in models: projectile (optional drag), rc_circuit, rl_circuit, orbit (two-body, velocity Verlet), queue (M/M/1 discrete-event,
compared with theory), monte_carlo_pi, sir (epidemic compartments), grid_robot (2D grid with obstacles). The digital twin
(`twin_predict`) mirrors the device-hub manifests and predicts state and limit violations without touching a device.

**Budgets:** step budget (default 300,000), CPU budget 2 s on render-free (10 s on local-full), at most 200 stored samples, bounded
parameter ranges. A run that hits a budget reports "stopped" and gives no result. The kill switch (`/stop`, `/estop`) halts simulations.

**Honesty:** results always print their assumptions and validity range plus a disclaimer: a simulation under stated assumptions,
not a measurement or a prediction of reality. The SIR model is a teaching model, not a forecast.

**Use in the device hub:** every device command is dry-run against the twin first (X4). **Checked against analytic values:**
projectile range 40.79 m (theory 40.79), orbit period at 400 km 92.41 min, RC charge to 4.966 V in 5 tau, SIR conserves population.
