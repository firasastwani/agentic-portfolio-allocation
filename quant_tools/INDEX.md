# Quant Tool Index

Generated from saved-tool metadata docstrings. Do not edit by hand.

The quant model searches this index first and receives only selected metadata during ordinary
analysis. When it is building or repairing a tool, it may request a small, explicit set of direct
dependency sources. The host verifies each content hash, enforces a source-context budget, and
mounts selected dependencies read-only in the sandbox. The full library is never prompt context.
Selected dependencies are a validated base for specialized analysis, not a limit on the
problem-specific methodology a specialized tool may add.

The host searches the general suite first. If it finds a compatible foundation, a specialized tool
declares and uses that dependency. If it finds none, the specialized tool may be built, gated, and
used for the current request with `pending_generalization` status; afterward the host queues a
generalizable foundation and refactors the specialized tool onto it without blocking the request.

## General suite

_No tools saved yet._

## Specialized suite

_No tools saved yet._
