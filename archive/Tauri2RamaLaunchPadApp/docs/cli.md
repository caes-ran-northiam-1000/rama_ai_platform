# rama-launchpad (CLI)

```
rama-launchpad list [--json]
rama-launchpad status [--json]
rama-launchpad doctor [--json]      # per card: interpreter and where it came from, folder, port, probe, problem
rama-launchpad start <key>          # dependencies first; vision before the backend when enabled; waits for probes
rama-launchpad stop <key>           # owned processes only
rama-launchpad stop <key> --external  # needs allow_external_stop or the app's external_stop
```

The CLI reads the same settings, registry and owned-process records as the desktop app.
Processes it starts keep running after the command exits.
