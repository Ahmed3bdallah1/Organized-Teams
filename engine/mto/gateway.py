"""Cross-team message gateway: agent identity, routing policy and inboxes.

Every message between agents passes through Gateway.deliver(). The sender identity comes
from a per-activation token, never from a field the caller fills in.
"""
import hashlib
import secrets

from .model import (
    INTERNAL_TYPES, ORCHESTRATOR, PRIORITIES, SYSTEM_NOTICE, USER,
    GatewayDenied, Identity, MtoError,
)
from .store import now

FREE_UPWARD = ("TEAM_STATUS", "BLOCKER")
LEADER_OPS = ("HANDOFF", "ISSUE_REPORT", "REVISION_SUBMITTED")
ORCHESTRATOR_OPS = ("TEAM_ASSIGNMENT", "HANDOFF", "REVISION_REQUEST", "APPROVAL", "REJECTION")

PROTOCOL_FIELDS = (
    "message_id", "workflow_id", "task_id", "sender_team", "sender_role", "sender_agent",
    "recipient_team", "recipient_role", "recipient_agent", "message_type",
    "referenced_deliverable_id", "deliverable_version", "priority", "context", "evidence",
    "requested_action", "timestamp", "status",
)


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def deny_reason(sender, recipient, mtype, op=False):
    """Return why a route is forbidden, or None when it is allowed.

    op=True marks messages emitted by a state-changing command (submit, approve, ...),
    so protocol messages such as APPROVAL can never be sent without the matching transition.
    """
    if sender.agent_id == recipient.agent_id:
        return "an agent cannot message itself"
    team_roles = ("leader", "member")
    if sender.role in team_roles and recipient.role in team_roles and sender.team == recipient.team:
        return None if mtype in INTERNAL_TYPES else f"{mtype} is not an internal team message type"
    if sender.role == "member":
        return ("members may only message agents of their own team; "
                "anything for another team or the orchestrator goes through your team leader")
    if sender.role == "leader":
        if recipient.role == "orchestrator":
            if mtype in FREE_UPWARD or (op and mtype in LEADER_OPS):
                return None
            return f"leaders send {mtype} to the orchestrator only through its dedicated command"
        return "direct cross-team communication is prohibited; send it to the orchestrator"
    if sender.role == "orchestrator":
        if recipient.role == "leader":
            if mtype in FREE_UPWARD or (op and mtype in ORCHESTRATOR_OPS):
                return None
            return f"the orchestrator sends {mtype} only through its dedicated command"
        if recipient.role == "user" and (mtype == "BLOCKER" or (op and mtype == "FINAL_DELIVERY")):
            return None
        return "the orchestrator communicates only with team leaders and the user"
    if sender.role == "system":
        if recipient.role in ("orchestrator", "leader", "user") and mtype in (SYSTEM_NOTICE, "BLOCKER", "TEAM_STATUS"):
            return None
        return "engine notices go only to the orchestrator, team leaders or the user"
    return "this identity cannot send protocol messages"


class Gateway:
    def __init__(self, store):
        self.s = store

    def issue_token(self, wf, agent_id):
        """Issue a fresh token for one activation; any earlier token for the agent stops working."""
        token = secrets.token_urlsafe(24)
        self.s.update("agents", {"workflow_id": wf, "agent_id": agent_id}, token_hash=_hash(token))
        return token

    def identify(self, wf, token):
        row = self.s.one(
            "SELECT agent_id, team_id, role FROM agents WHERE workflow_id=? AND token_hash=?",
            (wf, _hash(token or "")),
        )
        if not row:
            raise GatewayDenied("unknown or expired agent token")
        return Identity(row["agent_id"], row["team_id"], row["role"])

    def resolve(self, wf, to):
        if to == "orchestrator":
            return ORCHESTRATOR
        if to == "user":
            return USER
        row = self.s.one(
            "SELECT agent_id, team_id, role FROM agents WHERE workflow_id=? AND agent_id=?", (wf, to))
        if not row:
            row = self.s.one(
                "SELECT agent_id, team_id, role FROM agents WHERE workflow_id=? AND team_id=? AND role='leader'",
                (wf, to))
        if not row:
            raise MtoError(f"unknown recipient {to!r}")
        return Identity(row["agent_id"], row["team_id"], row["role"])

    def deliver(self, wf, sender, recipient, mtype, *, op=False, task_id=None, deliverable_id=None,
                version=None, priority="normal", context=None, evidence=None, action=None):
        reason = deny_reason(sender, recipient, mtype, op)
        if reason:
            raise GatewayDenied(f"{sender.agent_id} -> {recipient.agent_id} ({mtype}) denied: {reason}")
        if priority not in PRIORITIES:
            raise MtoError(f"priority must be one of {PRIORITIES}")
        mid = self.s.next_id(wf, "message", "M")
        scope = "internal" if sender.team == recipient.team else "cross"
        self.s.insert(
            "messages", message_id=mid, workflow_id=wf, task_id=task_id,
            sender_team=sender.team, sender_role=sender.role, sender_agent=sender.agent_id,
            recipient_team=recipient.team, recipient_role=recipient.role, recipient_agent=recipient.agent_id,
            scope=scope, message_type=mtype, referenced_deliverable_id=deliverable_id,
            deliverable_version=version, priority=priority, context=context or {},
            evidence=evidence or [], requested_action=action, timestamp=now(), status="delivered",
        )
        self.s.event(wf, sender.agent_id, "message", id=mid, to=recipient.agent_id, type=mtype, scope=scope)
        return mid

    def inbox(self, wf, ident, peek=False, recent=0):
        if recent:  # already-read messages too, so a restarted agent can rebuild its context
            rows = self.s.all("SELECT * FROM messages WHERE workflow_id=? AND recipient_agent=? "
                              "ORDER BY seq DESC LIMIT ?", (wf, ident.agent_id, recent))
            return [{k: r[k] for k in PROTOCOL_FIELDS} for r in reversed(rows)]
        rows = self.s.all(
            "SELECT * FROM messages WHERE workflow_id=? AND recipient_agent=? AND status='delivered' ORDER BY seq",
            (wf, ident.agent_id),
        )
        if rows and not peek:
            self.s.run(
                "UPDATE messages SET status='read' WHERE workflow_id=? AND recipient_agent=? AND status='delivered'",
                (wf, ident.agent_id),
            )
        return [{k: r[k] for k in PROTOCOL_FIELDS} for r in rows]

    def unread_counts(self, wf):
        rows = self.s.all(
            "SELECT recipient_agent, COUNT(*) AS n FROM messages WHERE workflow_id=? AND status='delivered' "
            "GROUP BY recipient_agent", (wf,))
        return {r["recipient_agent"]: r["n"] for r in rows}
