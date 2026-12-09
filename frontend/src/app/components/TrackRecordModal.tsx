import { useEffect, useState, useCallback } from "react";
import {
  X,
  Phone,
  Calendar,
  Clock,
  TrendingUp,
  MessageSquare,
  CheckCircle2,
  AlertTriangle,
  FileText,
  Send,
} from "lucide-react";
import { accountsAPI, leadsAPI } from "../../lib/api";
import { formatDateTimeParts } from "../../lib/date";

interface TrackRecordModalProps {
  kind: "lead" | "account";
  entityId: string;
  onClose: () => void;
  onUpdated?: () => void;
}

const STAGE_LABELS: Record<string, string> = {
  prospecting: "Prospecting",
  qualification: "Qualification",
  needs_analysis: "Needs",
  value_proposition: "Value Prop",
  proposal: "Proposal",
  negotiation: "Negotiation",
  closed_won: "Won",
  closed_lost: "Lost",
};

export function TrackRecordModal({ kind, entityId, onClose, onUpdated }: TrackRecordModalProps) {
  const [data, setData] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const [interactionType, setInteractionType] = useState("call");
  const [outcome, setOutcome] = useState("INTERESTED");
  const [durationMinutes, setDurationMinutes] = useState("");
  const [notes, setNotes] = useState("");
  const [nextAction, setNextAction] = useState("");
  const [nextFollowupDate, setNextFollowupDate] = useState("");
  const [leadStatus, setLeadStatus] = useState("");

  const loadTrackRecord = useCallback(async () => {
    try {
      setLoading(true);
      const res =
        kind === "lead"
          ? await leadsAPI.trackRecord(entityId)
          : await accountsAPI.trackRecord(entityId);
      setData(res.data);
    } catch (err: any) {
      console.error("Failed to load track record:", err);
      alert(err.response?.data?.detail || "Failed to load track record.");
    } finally {
      setLoading(false);
    }
  }, [kind, entityId]);

  useEffect(() => {
    loadTrackRecord();
  }, [loadTrackRecord]);

  const handleLogInteraction = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!notes.trim()) return;
    try {
      setSaving(true);
      const payload: Record<string, any> = {
        interaction_type: interactionType,
        outcome: outcome || undefined,
        notes: notes.trim(),
        duration_seconds: durationMinutes ? Math.round(Number(durationMinutes) * 60) : undefined,
        next_action: nextAction.trim() || undefined,
        next_followup_date: nextFollowupDate ? new Date(nextFollowupDate).toISOString() : undefined,
      };
      if (kind === "lead" && leadStatus) {
        payload.lead_status = leadStatus;
      }

      const res =
        kind === "lead"
          ? await leadsAPI.logInteraction(entityId, payload)
          : await accountsAPI.logInteraction(entityId, payload);

      setData(res.data);
      setNotes("");
      setNextAction("");
      setNextFollowupDate("");
      setDurationMinutes("");
      onUpdated?.();
      window.dispatchEvent(new CustomEvent("leads-assignment-updated"));
    } catch (err: any) {
      console.error("Failed to log interaction:", err);
      alert(err.response?.data?.detail || "Failed to save interaction.");
    } finally {
      setSaving(false);
    }
  };

  const entity = data?.entity;
  const lastDiscussion = data?.last_discussion;
  const nextStep = data?.next_step;
  const dealProgress = data?.deal_progress;
  const activeDeal = dealProgress?.active_deal;
  const stageOrder: string[] = dealProgress?.stage_order || [];
  const currentStageIdx = activeDeal ? stageOrder.indexOf(activeDeal.stage) : -1;

  return (
    <div className="fixed inset-0 bg-background/85 backdrop-blur-sm z-50 flex items-center justify-center p-4">
      <div className="bg-card border border-border rounded-xl shadow-2xl w-full max-w-5xl max-h-[90vh] flex flex-col overflow-hidden animate-in fade-in zoom-in-95 duration-200">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-border bg-muted/20 shrink-0">
          <div>
            <div className="flex items-center gap-2.5">
              <span className="px-2 py-0.5 rounded bg-primary/15 text-primary text-[10px] font-bold uppercase">
                {kind === "lead" ? "Lead Track Record" : "Customer Track Record"}
              </span>
              <h2 className="text-base font-bold text-foreground">
                {entity?.name || "Loading..."}
              </h2>
              {entity?.status && (
                <span className="px-2 py-0.5 rounded-full bg-secondary text-[10px] font-medium capitalize text-foreground">
                  {entity.status.replace(/_/g, " ")}
                </span>
              )}
            </div>
            {entity && (
              <p className="text-xs text-muted-foreground mt-1">
                {entity.company ? `${entity.company} • ` : ""}
                {entity.phone ? (
                  <a href={`tel:${entity.phone}`} className="font-mono text-primary hover:underline">
                    {entity.phone}
                  </a>
                ) : (
                  "No phone"
                )}
                {entity.email ? ` • ${entity.email}` : ""} • Owner: {entity.owner_name}
              </p>
            )}
          </div>
          <button
            onClick={onClose}
            className="p-2 rounded-full bg-secondary/50 hover:bg-secondary text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
          >
            <X size={16} />
          </button>
        </div>

        {/* Body */}
        {loading ? (
          <div className="flex items-center justify-center py-24">
            <span className="w-6 h-6 border-2 border-primary/30 border-t-primary rounded-full animate-spin" />
          </div>
        ) : (
          <div className="flex-1 overflow-y-auto p-6 space-y-6">
            {/* 3 Summary Cards: Last Talked, Deal Progress, Next Action */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              {/* Last Talked */}
              <div className="p-4 rounded-lg border border-border bg-background/60 space-y-2">
                <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  <span>Last Discussion & Outcome</span>
                  <MessageSquare size={13} className="text-indigo-400" />
                </div>
                {lastDiscussion ? (
                  <>
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-xs font-semibold text-foreground">
                        {lastDiscussion.title}
                      </span>
                      {lastDiscussion.outcome && (
                        <span className="px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-300 text-[10px] font-semibold">
                          {lastDiscussion.outcome}
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-muted-foreground line-clamp-3">
                      {lastDiscussion.notes}
                    </p>
                    <p className="text-[10px] font-mono text-muted-foreground/80">
                      {lastDiscussion.by_user} •{" "}
                      {(() => {
                        const dt = formatDateTimeParts(lastDiscussion.timestamp);
                        return dt ? `${dt.date} ${dt.time}` : "";
                      })()}
                    </p>
                  </>
                ) : (
                  <p className="text-xs text-muted-foreground">No calls or discussions logged yet.</p>
                )}
              </div>

              {/* Deal Stage Progress */}
              <div className="p-4 rounded-lg border border-border bg-background/60 space-y-2">
                <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  <span>Deal Progress</span>
                  <TrendingUp size={13} className="text-emerald-400" />
                </div>
                {activeDeal ? (
                  <>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-foreground truncate">
                        {activeDeal.name}
                      </span>
                      <span className="text-xs font-mono font-bold text-emerald-400 shrink-0">
                        ₹{Number(activeDeal.amount || 0).toLocaleString("en-IN")}
                      </span>
                    </div>
                    {/* Visual Stage Stepper */}
                    <div className="flex items-center gap-1 pt-1">
                      {stageOrder.map((st, idx) => {
                        const isLost = activeDeal.stage === "closed_lost";
                        const reached = !isLost && currentStageIdx >= idx;
                        return (
                          <div
                            key={st}
                            title={STAGE_LABELS[st] || st}
                            className={`h-1.5 flex-1 rounded-full ${
                              isLost
                                ? "bg-rose-500/40"
                                : reached
                                ? "bg-emerald-500"
                                : "bg-secondary"
                            }`}
                          />
                        );
                      })}
                    </div>
                    <p className="text-[11px] text-muted-foreground">
                      Stage:{" "}
                      <span className="font-semibold text-foreground capitalize">
                        {activeDeal.stage.replace(/_/g, " ")}
                      </span>
                      {data?.quotations?.length > 0 ? ` • ${data.quotations.length} Quote(s)` : ""}
                    </p>
                  </>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    No active deal created yet.
                    {data?.quotations?.length > 0 ? ` (${data.quotations.length} quotation(s))` : ""}
                  </p>
                )}
              </div>

              {/* Next Action & Follow-up */}
              <div
                className={`p-4 rounded-lg border space-y-2 ${
                  nextStep?.is_overdue
                    ? "border-rose-500/50 bg-rose-500/10"
                    : "border-border bg-background/60"
                }`}
              >
                <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  <span>Next Action & Follow-up</span>
                  {nextStep?.is_overdue ? (
                    <AlertTriangle size={13} className="text-rose-400" />
                  ) : (
                    <Calendar size={13} className="text-amber-400" />
                  )}
                </div>
                {nextStep ? (
                  <>
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-xs font-semibold text-foreground">{nextStep.action}</span>
                      {nextStep.is_overdue && (
                        <span className="px-1.5 py-0.5 rounded bg-rose-500 text-white text-[9px] font-bold uppercase">
                          Overdue
                        </span>
                      )}
                    </div>
                    <p className="text-xs font-mono text-amber-300">
                      {(() => {
                        const dt = formatDateTimeParts(nextStep.due_date);
                        return dt ? `Follow-up: ${dt.date} ${dt.time}` : "No follow-up time set";
                      })()}
                    </p>
                    {nextStep.assigned_to_name && (
                      <p className="text-[10px] text-muted-foreground">
                        Assigned to: {nextStep.assigned_to_name}
                      </p>
                    )}
                  </>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    No next follow-up scheduled yet. Add one below!
                  </p>
                )}
              </div>
            </div>

            {/* Log Discussion + Next Follow-up Form */}
            <form
              onSubmit={handleLogInteraction}
              className="p-4 rounded-lg border border-primary/30 bg-primary/5 space-y-3"
            >
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold text-foreground flex items-center gap-2">
                  <Phone size={13} className="text-primary" />
                  Log What Was Discussed & Schedule Next Follow-up
                </h4>
              </div>

              <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-semibold text-muted-foreground uppercase">
                    Interaction Type
                  </label>
                  <select
                    value={interactionType}
                    onChange={(e) => setInteractionType(e.target.value)}
                    className="px-2.5 py-1.5 text-xs bg-background border border-border rounded text-foreground"
                  >
                    <option value="call">Phone Call</option>
                    <option value="meeting">Meeting</option>
                    <option value="demo">Product Demo</option>
                    <option value="follow_up">Follow-up</option>
                    <option value="email">Email</option>
                    <option value="other">Other</option>
                  </select>
                </div>

                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-semibold text-muted-foreground uppercase">
                    Outcome (Kya Hua)
                  </label>
                  <select
                    value={outcome}
                    onChange={(e) => setOutcome(e.target.value)}
                    className="px-2.5 py-1.5 text-xs bg-background border border-border rounded text-foreground"
                  >
                    <option value="INTERESTED">Interested</option>
                    <option value="CALLBACK">Call Back Later</option>
                    <option value="NO_ANSWER">No Answer</option>
                    <option value="LEFT_MESSAGE">Left Message</option>
                    <option value="NOT_INTERESTED">Not Interested</option>
                    <option value="OTHER">Other</option>
                  </select>
                </div>

                <div className="flex flex-col gap-1">
                  <label className="text-[10px] font-semibold text-muted-foreground uppercase">
                    Duration (Minutes)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="0.5"
                    value={durationMinutes}
                    onChange={(e) => setDurationMinutes(e.target.value)}
                    placeholder="e.g. 5"
                    className="px-2.5 py-1.5 text-xs bg-background border border-border rounded text-foreground font-mono"
                  />
                </div>

                {kind === "lead" && (
                  <div className="flex flex-col gap-1">
                    <label className="text-[10px] font-semibold text-muted-foreground uppercase">
                      Update Lead Status
                    </label>
                    <select
                      value={leadStatus}
                      onChange={(e) => setLeadStatus(e.target.value)}
                      className="px-2.5 py-1.5 text-xs bg-background border border-border rounded text-foreground"
                    >
                      <option value="">Keep / Auto In Process</option>
                      <option value="IN_PROCESS">In Process</option>
                      <option value="ASSIGNED">Assigned</option>
                      <option value="RECYCLED">Recycled</option>
                      <option value="DEAD">Dead</option>
                    </select>
                  </div>
                )}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div className="md:col-span-2 flex flex-col gap-1">
                  <label className="text-[10px] font-semibold text-muted-foreground uppercase">
                    What Was Discussed (Kya Baat Hui) *
                  </label>
                  <textarea
                    required
                    value={notes}
                    onChange={(e) => setNotes(e.target.value)}
                    rows={2}
                    placeholder="Write client requirements, pricing discussed, objections, etc..."
                    className="px-3 py-2 text-xs bg-background border border-border rounded text-foreground"
                  />
                </div>

                <div className="flex flex-col gap-2">
                  <div className="flex flex-col gap-1">
                    <label className="text-[10px] font-semibold text-muted-foreground uppercase">
                      Next Action (Aage Kya Karna Hai)
                    </label>
                    <input
                      value={nextAction}
                      onChange={(e) => setNextAction(e.target.value)}
                      placeholder="e.g. Send Quotation / Call back"
                      className="px-2.5 py-1.5 text-xs bg-background border border-border rounded text-foreground"
                    />
                  </div>
                  <div className="flex flex-col gap-1">
                    <label className="text-[10px] font-semibold text-muted-foreground uppercase">
                      Next Follow-up Date & Time
                    </label>
                    <input
                      type="datetime-local"
                      value={nextFollowupDate}
                      onChange={(e) => setNextFollowupDate(e.target.value)}
                      className="px-2.5 py-1.5 text-xs bg-background border border-border rounded text-foreground"
                    />
                  </div>
                </div>
              </div>

              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={saving}
                  className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded bg-primary hover:bg-primary/90 text-white text-xs font-semibold transition-colors disabled:opacity-50 cursor-pointer"
                >
                  <Send size={12} />
                  {saving ? "Saving..." : "Save Discussion & Next Step"}
                </button>
              </div>
            </form>

            {/* Full Chronological History */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
                  <Clock size={13} /> Complete History ({data?.timeline?.length || 0})
                </h4>
              </div>

              {(data?.timeline || []).length === 0 ? (
                <div className="text-center py-8 text-xs text-muted-foreground border border-dashed border-border rounded-lg">
                  No history recorded yet.
                </div>
              ) : (
                <div className="space-y-2">
                  {(data?.timeline || []).map((ev: any) => {
                    const dt = formatDateTimeParts(ev.timestamp);
                    return (
                      <div
                        key={ev.id}
                        className="p-3 rounded-lg border border-border bg-background/50 flex items-start justify-between gap-4"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="px-1.5 py-0.5 rounded bg-secondary text-[9px] font-bold uppercase text-foreground">
                              {ev.category}
                            </span>
                            <span className="text-xs font-semibold text-foreground">{ev.title}</span>
                            {ev.outcome && (
                              <span className="px-1.5 py-0.5 rounded bg-primary/15 text-primary text-[9px] font-semibold">
                                {ev.outcome}
                              </span>
                            )}
                            {ev.duration_seconds ? (
                              <span className="text-[10px] font-mono text-muted-foreground">
                                ({Math.round(ev.duration_seconds)}s)
                              </span>
                            ) : null}
                          </div>
                          <p className="text-xs text-muted-foreground mt-1 whitespace-pre-wrap">
                            {ev.notes}
                          </p>
                          <p className="text-[10px] text-muted-foreground/70 mt-1">
                            By: {ev.by_user}
                          </p>
                        </div>
                        <div className="shrink-0 text-right font-mono text-[10px] text-muted-foreground">
                          {dt ? (
                            <>
                              <div>{dt.date}</div>
                              <div className="uppercase">{dt.time}</div>
                            </>
                          ) : (
                            "—"
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
