"""The lab's objects (ADR-0010): the ontology's object and link types as a runtime layer.

``knowledge/ontology.yaml`` declares them; :class:`ObjectService` searches, opens and links them and traces their
lineage, for one clearance. The ``objects.*`` and ``lineage.graph`` ops serve them to people, agents and MCP clients.
"""

from resilink.objects.model import LinkType, ObjectType, Ontology, load_ontology
from resilink.objects.service import ObjectAccessDenied, ObjectService, Ref

__all__ = ["LinkType", "ObjectAccessDenied", "ObjectService", "ObjectType", "Ontology", "Ref", "load_ontology"]
