"""The composition root, shared by every host.

Modules never import each other. Here each module's services are built and its ports are
given the modules that answer them, one folder per module (`wiring.py` builds the module,
the other files are its ports and message templates). Only hosts and tests import this
package; a module, `platform`, `integrations` or `ai` never does."""
