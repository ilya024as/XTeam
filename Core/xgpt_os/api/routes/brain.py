"""Intent analysis and knowledge-graph (brain) query routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import Depends, Request

from xgpt_os.api.routes._router import router
from xgpt_os.core import provenance
from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.core.knowledge import KnowledgeGraph
from xgpt_os.core.project import PROJECT_DNA
from xgpt_os.core.tools import tool_registry
from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.schemas import IntentAnalyzeRequest
from xgpt_os.security import require_session


# ---------------------------------------------------------------- intelligence
@router.post("/intent/analyze", dependencies=[Depends(require_session)])
def analyze_intent(body: IntentAnalyzeRequest, request: Request) -> dict[str, Any]:
    """Explain how XGPT understood a request, without executing anything."""

    engine = request.app.state.intent_engine
    intent = engine.analyze(body.text, body.context)
    return {"intent": intent.to_dict(), "executed": False}


@router.get("/brain", dependencies=[Depends(require_session)])
def project_brain(request: Request) -> dict[str, Any]:
    """Aggregate project DNA, tiered memory, decisions and tool evidence."""

    database: Database = request.app.state.database
    gateway: UnifiedGateway = request.app.state.unified_gateway
    memory = request.app.state.memory_manager.search("", 50)
    kinds: dict[str, int] = {}
    categories: dict[str, int] = {}
    for item in memory:
        kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
        categories[item["category"]] = categories.get(item["category"], 0) + 1
    decisions = []
    for row in database.list_audit(120):
        if row["action"].startswith(("mission.autopilot", "diagnostics.repair", "memory.")):
            decisions.append(
                {
                    "id": row["id"],
                    "actor": row["actor"],
                    "action": row["action"],
                    "decision": row["decision"],
                    "mission_id": row["mission_id"],
                    "details": json.loads(row["details_json"]),
                    "created_at": row["created_at"],
                }
            )
        if len(decisions) >= 12:
            break
    registry: CapabilityRegistry = request.app.state.capability_registry
    capabilities = registry.list()
    opencode = request.app.state.opencode_status.snapshot()
    return {
        "project": PROJECT_DNA,
        "product_stage": "autonomous-assistant",
        "source": provenance.snapshot(database),
        "knowledge_graph": request.app.state.knowledge_graph.summary(),
        "memory": {
            "count": len(memory),
            "kinds": kinds,
            "categories": categories,
            "recent": memory[:12],
        },
        "decisions": decisions,
        "capabilities": {
            "available": [item["id"] for item in capabilities if item["state"] == "AVAILABLE"],
            "total": len(capabilities),
        },
        "tools": tool_registry(gateway.execution),
        "opencode": {
            "installed": opencode["installed"],
            "path": opencode["binary_path"],
            "integration": opencode["integration"],
            "server": opencode,
        },
    }


@router.get("/brain/graph", dependencies=[Depends(require_session)])
def brain_graph(request: Request, limit: int = 50) -> dict[str, Any]:
    """Return a bounded, evidence-backed slice of the local knowledge graph."""

    graph: KnowledgeGraph = request.app.state.knowledge_graph
    return graph.snapshot(limit)


@router.get("/brain/search", dependencies=[Depends(require_session)])
def brain_search(request: Request, q: str = "", limit: int = 50) -> dict[str, Any]:
    """Rank real graph nodes lexically with a bounded graph-neighbour signal."""

    graph: KnowledgeGraph = request.app.state.knowledge_graph
    return graph.search(q[:200], limit)
