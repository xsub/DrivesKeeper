# Security policy

This is an alpha with no production support or guaranteed response time. Only the current development branch receives fixes.

Report vulnerabilities through the repository's **Security → Report a vulnerability** option if available. If private reporting is unavailable, contact the maintainer using a private channel on their GitHub profile; do not post exploit details or sensitive disk telemetry in a public issue. This project does not designate a separate security email address.

Before sharing telemetry, redact serial numbers, WWNs, hostnames, private filesystem paths and infrastructure identifiers. Configuration, executable paths and the state directory must be administrator-controlled when running as root. Never run this program from a directory writable by untrusted users. It invokes only fixed metadata-query commands, but those executables and their search path are part of the trust boundary.

No network service is provided. DrivesKeeper does not send telemetry externally or execute automatic repairs. Source changes and dependency updates still require review; telemetry availability and successful notification delivery are separate concerns.
