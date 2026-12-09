import { useState, useEffect, useCallback, useMemo } from "react";
import { useSearchParams } from "react-router";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from "recharts";
import {
  Users,
  Phone,
  TrendingUp,
  CheckSquare,
  Activity,
  Download,
  Printer,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
  Clock,
  IndianRupee,
  Search,
  UserCheck,
  BellRing,
  Sparkles,
} from "lucide-react";
import { reportsAPI } from "../../lib/api";
import { getUser } from "../../lib/auth";
import { formatDateTimeParts } from "../../lib/date";
import { TrackRecordModal } from "./TrackRecordModal";

interface ExecutiveReportsProps {
  initialExecutiveId?: string;
  embedded?: boolean;
}

type DatePreset = "today" | "yesterday" | "7d" | "month" | "all" | "custom";
type DetailTab = "track_records" | "process" | "calls" | "deals" | "leads" | "tasks";

function toLocalYMD(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function getPresetDates(preset: DatePreset): { start?: string; end?: string } {
  const now = new Date();
  if (preset === "today") {
    const ymd = toLocalYMD(now);
    return { start: ymd, end: ymd };
  }
  if (preset === "yesterday") {
    const yest = new Date(now);
    yest.setDate(now.getDate() - 1);
    const ymd = toLocalYMD(yest);
    return { start: ymd, end: ymd };
  }
  if (preset === "7d") {
    const start = new Date(now);
    start.setDate(now.getDate() - 6);
    return { start: toLocalYMD(start), end: toLocalYMD(now) };
  }
  if (preset === "month") {
    const start = new Date(now.getFullYear(), now.getMonth(), 1);
    return { start: toLocalYMD(start), end: toLocalYMD(now) };
  }
  return {};
}

function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return "0m 0s";
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  const secs = seconds % 60;
  if (hrs > 0) return `${hrs}h ${mins}m`;
  return `${mins}m ${secs}s`;
}

function formatINR(amount: number): string {
  return `₹${Number(amount || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
}

function csvEscape(value: unknown): string {
  const str = value === null || value === undefined ? "" : String(value);
  return `"${str.replace(/"/g, '""')}"`;
}

export function ExecutiveReports({ initialExecutiveId, embedded = false }: ExecutiveReportsProps = {}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const currentUser = useMemo(() => getUser(), []);
  const roleStr = (currentUser?.role || "").toLowerCase();
  const canViewAllExecutives =
    roleStr.includes("admin") ||
    roleStr === "system administrator" ||
    roleStr.includes("manager");

  const initialUserId =
    initialExecutiveId ||
    searchParams.get("user") ||
    (!canViewAllExecutives ? currentUser?.id || "" : "");

  const [preset, setPreset] = useState<DatePreset>("today");
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");

  const [teamRows, setTeamRows] = useState<any[]>([]);
  const [selectedUserId, setSelectedUserId] = useState<string>(initialUserId);
  const [detail, setDetail] = useState<any | null>(null);

  const [loadingTeam, setLoadingTeam] = useState<boolean>(canViewAllExecutives);
  const [loadingDetail, setLoadingDetail] = useState<boolean>(false);
  const [showTeamTable, setShowTeamTable] = useState<boolean>(canViewAllExecutives && !initialUserId);

  const [activeTab, setActiveTab] = useState<DetailTab>("track_records");
  const [processFilter, setProcessFilter] = useState<string>("all");
  const [tabSearch, setTabSearch] = useState("");
  const [trackRecordTarget, setTrackRecordTarget] = useState<{
    kind: "lead" | "account";
    id: string;
  } | null>(null);

  const dateParams = useMemo(() => {
    const tzOffset = new Date().getTimezoneOffset();
    if (preset === "custom") {
      return {
        ...(customStart ? { start_date: customStart } : {}),
        ...(customEnd ? { end_date: customEnd } : {}),
        tz_offset_minutes: tzOffset,
      };
    }
    const { start, end } = getPresetDates(preset);
    return {
      ...(start ? { start_date: start } : {}),
      ...(end ? { end_date: end } : {}),
      tz_offset_minutes: tzOffset,
    };
  }, [preset, customStart, customEnd]);

  useEffect(() => {
    if (initialExecutiveId && canViewAllExecutives) {
      setSelectedUserId(initialExecutiveId);
      setShowTeamTable(false);
    }
  }, [initialExecutiveId, canViewAllExecutives]);

  const loadTeam = useCallback(async () => {
    if (!canViewAllExecutives) {
      setTeamRows([]);
      setLoadingTeam(false);
      return;
    }
    try {
      setLoadingTeam(true);
      const res = await reportsAPI.executives(dateParams);
      const list = res.data?.executives || [];
      setTeamRows(list);
      if (!selectedUserId && list.length > 0) {
        const firstSales =
          list.find((r: any) => (r.role || "").toLowerCase().includes("sales")) || list[0];
        setSelectedUserId(firstSales.user_id);
      }
    } catch (err) {
      console.error("Failed to load executive reports:", err);
    } finally {
      setLoadingTeam(false);
    }
  }, [dateParams, selectedUserId, canViewAllExecutives]);

  const loadDetail = useCallback(async () => {
    if (!selectedUserId) {
      setDetail(null);
      return;
    }
    try {
      setLoadingDetail(true);
      const res = await reportsAPI.executiveDetail(selectedUserId, dateParams);
      setDetail(res.data);
    } catch (err) {
      console.error("Failed to load executive detail:", err);
    } finally {
      setLoadingDetail(false);
    }
  }, [selectedUserId, dateParams]);

  useEffect(() => {
    loadTeam();
  }, [loadTeam]);

  useEffect(() => {
    loadDetail();
  }, [loadDetail]);

  const handleSelectExecutive = (userId: string) => {
    setSelectedUserId(userId);
    if (!embedded) {
      setSearchParams({ user: userId });
    }
  };

  const handleExportCSV = () => {
    if (!detail) return;
    const lines: string[] = [];
    const s = detail.summary || {};

    lines.push(["Sales Executive Report", detail.executive?.full_name, detail.executive?.email].map(csvEscape).join(","));
    lines.push(["Date Range", dateParams.start_date || "All Time", dateParams.end_date || "Present"].map(csvEscape).join(","));
    lines.push("");
    lines.push(["Metric", "Value"].map(csvEscape).join(","));
    [
      ["Leads Assigned", s.leads_assigned],
      ["Leads Checked", s.leads_checked],
      ["Leads Unchecked", s.leads_unchecked],
      ["Leads Converted", s.leads_converted],
      ["Avg Check Response (min)", s.avg_check_minutes ?? "N/A"],
      ["Calls Logged", s.calls_count],
      ["Total Call Duration", formatDuration(s.total_call_seconds)],
      ["Deals Total", s.deals_total],
      ["Deals Won", s.deals_won],
      ["Won Revenue (INR)", s.won_revenue],
      ["Open Pipeline (INR)", s.pipeline_value],
      ["Tasks Completed", s.tasks_completed],
      ["Overdue Tasks", s.tasks_overdue],
      ["Overdue Follow-ups", s.overdue_followups],
    ].forEach((row) => lines.push(row.map(csvEscape).join(",")));

    lines.push("");
    lines.push(["PROCESS TIMELINE", "Category", "Action", "Title", "Description", "Timestamp"].map(csvEscape).join(","));
    (detail.process_timeline || []).forEach((ev: any) => {
      lines.push(
        ["Timeline", ev.category, ev.action, ev.title, ev.description, ev.timestamp]
          .map(csvEscape)
          .join(",")
      );
    });

    lines.push("");
    lines.push(["CALLS", "Phone", "Type", "Duration(s)", "Outcome", "Lead", "Notes", "Created At"].map(csvEscape).join(","));
    (detail.calls || []).forEach((c: any) => {
      lines.push(
        ["Call", c.phone_number, c.call_type, c.duration, c.outcome, c.lead_name, c.notes, c.created_at]
          .map(csvEscape)
          .join(",")
      );
    });

    lines.push("");
    lines.push(["DEALS", "Name", "Account", "Stage", "Amount(INR)", "Probability", "Close Date"].map(csvEscape).join(","));
    (detail.deals || []).forEach((d: any) => {
      lines.push(
        ["Deal", d.name, d.account_name, d.stage, d.amount, d.probability, d.close_date]
          .map(csvEscape)
          .join(",")
      );
    });

    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `executive-report-${(detail.executive?.full_name || "user").replace(/\s+/g, "-").toLowerCase()}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const filteredTrackRecords = useMemo(() => {
    const list = detail?.customer_track_records || [];
    const q = tabSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (r: any) =>
        (r.name || "").toLowerCase().includes(q) ||
        (r.company || "").toLowerCase().includes(q) ||
        (r.phone || "").toLowerCase().includes(q) ||
        (r.deal_name || "").toLowerCase().includes(q) ||
        (r.deal_stage || "").toLowerCase().includes(q) ||
        (r.next_action || "").toLowerCase().includes(q) ||
        (r.last_discussion?.notes || "").toLowerCase().includes(q)
    );
  }, [detail, tabSearch]);

  const filteredProcess = useMemo(() => {
    const list = detail?.process_timeline || [];
    const q = tabSearch.trim().toLowerCase();
    return list.filter((item: any) => {
      const catOk = processFilter === "all" || item.category === processFilter;
      const qOk =
        !q ||
        (item.title || "").toLowerCase().includes(q) ||
        (item.description || "").toLowerCase().includes(q) ||
        (item.entity_type || "").toLowerCase().includes(q);
      return catOk && qOk;
    });
  }, [detail, processFilter, tabSearch]);

  const filteredCalls = useMemo(() => {
    const list = detail?.calls || [];
    const q = tabSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (c: any) =>
        (c.phone_number || "").toLowerCase().includes(q) ||
        (c.outcome || "").toLowerCase().includes(q) ||
        (c.lead_name || "").toLowerCase().includes(q) ||
        (c.notes || "").toLowerCase().includes(q)
    );
  }, [detail, tabSearch]);

  const filteredDeals = useMemo(() => {
    const list = detail?.deals || [];
    const q = tabSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (d: any) =>
        (d.name || "").toLowerCase().includes(q) ||
        (d.account_name || "").toLowerCase().includes(q) ||
        (d.stage || "").toLowerCase().includes(q)
    );
  }, [detail, tabSearch]);

  const filteredLeads = useMemo(() => {
    const list = detail?.leads || [];
    const q = tabSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (l: any) =>
        (l.full_name || "").toLowerCase().includes(q) ||
        (l.company || "").toLowerCase().includes(q) ||
        (l.phone || "").toLowerCase().includes(q) ||
        (l.status || "").toLowerCase().includes(q)
    );
  }, [detail, tabSearch]);

  const filteredTasks = useMemo(() => {
    const list = detail?.tasks || [];
    const q = tabSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (t: any) =>
        (t.title || "").toLowerCase().includes(q) ||
        (t.status || "").toLowerCase().includes(q) ||
        (t.priority || "").toLowerCase().includes(q)
    );
  }, [detail, tabSearch]);

  const summary = detail?.summary || {};
  const exec = detail?.executive;

  return (
    <div className="flex flex-col h-full bg-background" style={{ fontFamily: "var(--font-sans)" }}>
      {/* Top Toolbar */}
      <div className="flex flex-wrap items-center gap-3 px-6 py-4 border-b border-border bg-card shrink-0">
        <div className="flex items-center gap-2">
          <Users size={16} className="text-primary" />
          <h2 className="text-sm font-semibold text-foreground">
            {canViewAllExecutives ? "Sales Executive Reports" : "My Performance & Track Record Report"}
          </h2>
        </div>

        {/* Executive Selector */}
        {canViewAllExecutives && (
          <select
            value={selectedUserId}
            onChange={(e) => handleSelectExecutive(e.target.value)}
            className="px-3 py-1.5 text-xs bg-secondary/50 border border-border rounded text-foreground focus:outline-none focus:border-primary min-w-[220px]"
          >
            <option value="">Select Executive...</option>
            {teamRows.map((r) => (
              <option key={r.user_id} value={r.user_id}>
                {r.full_name} ({r.role})
              </option>
            ))}
          </select>
        )}

        {/* Date Presets */}
        <div className="flex items-center gap-1 border border-border rounded overflow-hidden">
          {[
            { id: "today", label: "Today" },
            { id: "yesterday", label: "Yesterday" },
            { id: "7d", label: "7 Days" },
            { id: "month", label: "This Month" },
            { id: "all", label: "All Time" },
            { id: "custom", label: "Custom" },
          ].map((p) => (
            <button
              key={p.id}
              onClick={() => setPreset(p.id as DatePreset)}
              className={`px-2.5 py-1.5 text-[11px] font-medium transition-colors cursor-pointer ${
                preset === p.id
                  ? "bg-primary text-white"
                  : "text-muted-foreground hover:text-foreground hover:bg-white/5"
              }`}
            >
              {p.label}
            </button>
          ))}
        </div>

        {preset === "custom" && (
          <div className="flex items-center gap-2">
            <input
              type="date"
              value={customStart}
              onChange={(e) => setCustomStart(e.target.value)}
              className="px-2 py-1 text-xs bg-secondary/50 border border-border rounded text-foreground"
            />
            <span className="text-xs text-muted-foreground">to</span>
            <input
              type="date"
              value={customEnd}
              onChange={(e) => setCustomEnd(e.target.value)}
              className="px-2 py-1 text-xs bg-secondary/50 border border-border rounded text-foreground"
            />
          </div>
        )}

        <div className="ml-auto flex items-center gap-2">
          {canViewAllExecutives && (
            <button
              onClick={() => setShowTeamTable((v: boolean) => !v)}
              className={`px-3 py-1.5 text-xs font-medium border rounded transition-colors cursor-pointer ${
                showTeamTable
                  ? "bg-primary/15 border-primary text-primary"
                  : "bg-white/5 border-border text-foreground hover:bg-white/10"
              }`}
            >
              {showTeamTable ? "Hide Team Comparison" : "Team Comparison"}
            </button>
          )}
          <button
            onClick={() => {
              loadTeam();
              loadDetail();
            }}
            className="p-1.5 border border-border rounded text-muted-foreground hover:text-foreground hover:bg-white/5 transition-colors cursor-pointer"
            title="Refresh Report"
          >
            <RefreshCw size={14} />
          </button>
          {detail && (
            <>
              <button
                onClick={handleExportCSV}
                className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 rounded hover:bg-emerald-500/25 transition-colors cursor-pointer"
              >
                <Download size={13} /> Export CSV
              </button>
              <button
                onClick={() => window.print()}
                className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium bg-white/5 text-foreground border border-border rounded hover:bg-white/10 transition-colors cursor-pointer"
              >
                <Printer size={13} /> Print
              </button>
            </>
          )}
        </div>
      </div>

      {/* Main Content */}
      <div className="flex-1 overflow-auto p-6 space-y-6">
        {/* Team Comparison Leaderboard */}
        {canViewAllExecutives && showTeamTable && (
          <div className="rounded-lg border border-border bg-card overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-secondary/20">
              <div className="flex items-center gap-2">
                <TrendingUp size={14} className="text-primary" />
                <h3 className="text-xs font-semibold text-foreground">
                  Team Performance Comparison ({teamRows.length} Active Users)
                </h3>
              </div>
              <span className="text-[11px] text-muted-foreground">
                Click any executive to inspect full calls, deals & daily process
              </span>
            </div>

            {loadingTeam ? (
              <div className="flex items-center justify-center py-10">
                <span className="w-5 h-5 border-2 border-primary/30 border-t-primary rounded-full animate-spin" />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs border-collapse">
                  <thead>
                    <tr className="border-b border-border bg-secondary/30 text-[10px] uppercase tracking-wider text-muted-foreground">
                      <th className="px-4 py-2.5 text-left">Executive</th>
                      <th className="px-3 py-2.5 text-right">Leads</th>
                      <th className="px-3 py-2.5 text-right">Unchecked</th>
                      <th className="px-3 py-2.5 text-right">Avg SLA</th>
                      <th className="px-3 py-2.5 text-right">Calls</th>
                      <th className="px-3 py-2.5 text-right">Talk Time</th>
                      <th className="px-3 py-2.5 text-right">Deals (Won)</th>
                      <th className="px-3 py-2.5 text-right">Won Revenue</th>
                      <th className="px-3 py-2.5 text-right">Overdue</th>
                      <th className="px-3 py-2.5 text-left">Last Active</th>
                      <th className="px-4 py-2.5 text-right">Report</th>
                    </tr>
                  </thead>
                  <tbody>
                    {teamRows.map((row) => {
                      const isSelected = row.user_id === selectedUserId;
                      const lastAct = formatDateTimeParts(row.last_activity_at);
                      const totalOverdue = (row.overdue_followups || 0) + (row.tasks_overdue || 0);
                      return (
                        <tr
                          key={row.user_id}
                          onClick={() => handleSelectExecutive(row.user_id)}
                          className={`border-b border-border last:border-0 cursor-pointer transition-colors ${
                            isSelected ? "bg-primary/10" : "hover:bg-white/[0.03]"
                          }`}
                        >
                          <td className="px-4 py-2.5">
                            <div className="font-semibold text-foreground">{row.full_name}</div>
                            <div className="text-[10px] text-muted-foreground">
                              {row.role} • {row.email}
                            </div>
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono">{row.leads_assigned}</td>
                          <td className="px-3 py-2.5 text-right font-mono">
                            {row.leads_unchecked > 0 ? (
                              <span className="px-1.5 py-0.5 rounded bg-yellow-500 text-black font-bold text-[10px]">
                                {row.leads_unchecked}
                              </span>
                            ) : (
                              <span className="text-emerald-400">0</span>
                            )}
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono text-muted-foreground">
                            {row.avg_check_minutes != null ? `${row.avg_check_minutes}m` : "—"}
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono font-semibold text-foreground">
                            {row.calls_count}
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono text-muted-foreground">
                            {row.total_call_minutes}m
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono">
                            {row.deals_total} ({row.deals_won})
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono font-semibold text-emerald-400">
                            {formatINR(row.won_revenue)}
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono">
                            {totalOverdue > 0 ? (
                              <span className="text-rose-400 font-semibold">{totalOverdue}</span>
                            ) : (
                              <span className="text-muted-foreground">0</span>
                            )}
                          </td>
                          <td className="px-3 py-2.5 font-mono text-[10px] text-muted-foreground">
                            {lastAct ? `${lastAct.date} ${lastAct.time}` : "—"}
                          </td>
                          <td className="px-4 py-2.5 text-right">
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                handleSelectExecutive(row.user_id);
                              }}
                              className="px-2.5 py-1 rounded bg-primary/15 text-primary hover:bg-primary/25 text-[11px] font-medium cursor-pointer"
                            >
                              View
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {/* Selected Executive Detail */}
        {loadingDetail ? (
          <div className="flex items-center justify-center py-24">
            <span className="w-6 h-6 border-2 border-primary/30 border-t-primary rounded-full animate-spin" />
          </div>
        ) : detail && exec ? (
          <>
            {/* Executive Banner + Smart Insights */}
            <div className="rounded-lg border border-border bg-card p-5 flex flex-col lg:flex-row lg:items-center gap-5 justify-between">
              <div className="flex items-center gap-4">
                <div className="w-12 h-12 rounded-xl bg-primary/20 text-primary flex items-center justify-center font-mono font-bold text-base shrink-0">
                  {(exec.first_name?.[0] || "U").toUpperCase()}
                  {(exec.last_name?.[0] || "").toUpperCase()}
                </div>
                <div>
                  <div className="flex items-center gap-2.5">
                    <h3 className="text-base font-bold text-foreground">{exec.full_name}</h3>
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-primary/15 text-primary">
                      {exec.role}
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground mt-0.5 font-mono">
                    {exec.email}
                    {exec.phone ? ` • ${exec.phone}` : ""}
                  </p>
                </div>
              </div>

              {/* Smart Insights */}
              <div className="flex flex-wrap gap-2">
                {(detail.insights || []).map((ins: any, idx: number) => (
                  <div
                    key={idx}
                    title={ins.description}
                    className={`flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs ${
                      ins.level === "warning"
                        ? "border-amber-500/40 bg-amber-500/10 text-amber-300"
                        : ins.level === "success"
                        ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                        : "border-border bg-secondary/40 text-muted-foreground"
                    }`}
                  >
                    {ins.level === "warning" ? (
                      <AlertTriangle size={13} />
                    ) : ins.level === "success" ? (
                      <CheckCircle2 size={13} />
                    ) : (
                      <Sparkles size={13} />
                    )}
                    <span className="font-medium">{ins.title}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* KPI Cards */}
            <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
              <div className="p-4 rounded-lg border border-border bg-card">
                <div className="flex items-center justify-between text-muted-foreground text-[11px] mb-1">
                  <span>Leads Assigned</span>
                  <UserCheck size={14} className="text-primary" />
                </div>
                <p className="text-xl font-bold font-mono text-foreground">{summary.leads_assigned ?? 0}</p>
                <p className="text-[10px] text-muted-foreground mt-1">
                  {summary.leads_checked ?? 0} checked •{" "}
                  <span className={summary.leads_unchecked > 0 ? "text-yellow-400 font-semibold" : ""}>
                    {summary.leads_unchecked ?? 0} pending
                  </span>
                </p>
              </div>

              <div className="p-4 rounded-lg border border-border bg-card">
                <div className="flex items-center justify-between text-muted-foreground text-[11px] mb-1">
                  <span>Response SLA</span>
                  <Clock size={14} className="text-amber-400" />
                </div>
                <p className="text-xl font-bold font-mono text-foreground">
                  {summary.avg_check_minutes != null ? `${summary.avg_check_minutes}m` : "—"}
                </p>
                <p className="text-[10px] text-muted-foreground mt-1">
                  {summary.overdue_followups ?? 0} overdue follow-ups
                </p>
              </div>

              <div className="p-4 rounded-lg border border-border bg-card">
                <div className="flex items-center justify-between text-muted-foreground text-[11px] mb-1">
                  <span>Calls Logged</span>
                  <Phone size={14} className="text-indigo-400" />
                </div>
                <p className="text-xl font-bold font-mono text-foreground">{summary.calls_count ?? 0}</p>
                <p className="text-[10px] text-muted-foreground mt-1">
                  Talk time: {formatDuration(summary.total_call_seconds)}
                </p>
              </div>

              <div className="p-4 rounded-lg border border-border bg-card">
                <div className="flex items-center justify-between text-muted-foreground text-[11px] mb-1">
                  <span>Open Pipeline</span>
                  <TrendingUp size={14} className="text-purple-400" />
                </div>
                <p className="text-xl font-bold font-mono text-foreground">
                  {formatINR(summary.pipeline_value)}
                </p>
                <p className="text-[10px] text-muted-foreground mt-1">
                  {summary.deals_open ?? 0} open / {summary.deals_total ?? 0} total deals
                </p>
              </div>

              <div className="p-4 rounded-lg border border-border bg-card">
                <div className="flex items-center justify-between text-muted-foreground text-[11px] mb-1">
                  <span>Won Revenue</span>
                  <IndianRupee size={14} className="text-emerald-400" />
                </div>
                <p className="text-xl font-bold font-mono text-emerald-400">
                  {formatINR(summary.won_revenue)}
                </p>
                <p className="text-[10px] text-muted-foreground mt-1">
                  {summary.deals_won ?? 0} won • Win rate: {summary.win_rate ?? 0}%
                </p>
              </div>

              <div className="p-4 rounded-lg border border-border bg-card">
                <div className="flex items-center justify-between text-muted-foreground text-[11px] mb-1">
                  <span>Tasks & Process</span>
                  <Activity size={14} className="text-cyan-400" />
                </div>
                <p className="text-xl font-bold font-mono text-foreground">
                  {summary.activities_count ?? 0}
                </p>
                <p className="text-[10px] text-muted-foreground mt-1">
                  Tasks: {summary.tasks_completed ?? 0}/{summary.tasks_total ?? 0} done
                </p>
              </div>
            </div>

            {/* Charts & Breakdowns */}
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              {/* Daily Activity Chart */}
              <div className="lg:col-span-2 rounded-lg border border-border bg-card p-4">
                <h4 className="text-xs font-semibold text-foreground mb-3">
                  Daily Activity & Process Trend
                </h4>
                {(detail.daily_trend || []).length > 0 ? (
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={detail.daily_trend}>
                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                        <XAxis dataKey="date" tick={{ fontSize: 10, fill: "#8892b0" }} />
                        <YAxis tick={{ fontSize: 10, fill: "#8892b0" }} allowDecimals={false} />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: "#111827",
                            border: "1px solid #1f2937",
                            borderRadius: "8px",
                            fontSize: "11px",
                          }}
                        />
                        <Bar dataKey="calls" name="Calls" fill="#6366f1" radius={[3, 3, 0, 0]} />
                        <Bar dataKey="leads" name="Leads" fill="#f59e0b" radius={[3, 3, 0, 0]} />
                        <Bar dataKey="deals" name="Deals" fill="#10b981" radius={[3, 3, 0, 0]} />
                        <Bar dataKey="activities" name="Process Events" fill="#06b6d4" radius={[3, 3, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <div className="h-56 flex items-center justify-center text-xs text-muted-foreground">
                    No daily activity recorded in the selected date range.
                  </div>
                )}
              </div>

              {/* Pipeline Stage & Call Outcome Breakdown */}
              <div className="rounded-lg border border-border bg-card p-4 space-y-5">
                <div>
                  <h4 className="text-xs font-semibold text-foreground mb-2.5">Deal Stages</h4>
                  {(detail.deal_stage_breakdown || []).length === 0 ? (
                    <p className="text-xs text-muted-foreground">No deals in this period.</p>
                  ) : (
                    <div className="space-y-2">
                      {detail.deal_stage_breakdown.map((st: any) => (
                        <div key={st.stage} className="flex items-center justify-between text-xs">
                          <span className="capitalize text-muted-foreground">
                            {st.stage.replace(/_/g, " ")}
                          </span>
                          <span className="font-mono text-foreground">
                            {st.count} ({formatINR(st.amount)})
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="border-t border-border pt-4">
                  <h4 className="text-xs font-semibold text-foreground mb-2.5">Call Outcomes</h4>
                  {(detail.calls_by_outcome || []).length === 0 ? (
                    <p className="text-xs text-muted-foreground">No calls logged in this period.</p>
                  ) : (
                    <div className="space-y-2">
                      {detail.calls_by_outcome.map((co: any) => (
                        <div key={co.outcome} className="flex items-center justify-between text-xs">
                          <span className="text-muted-foreground">{co.outcome}</span>
                          <span className="px-2 py-0.5 rounded bg-secondary font-mono text-[11px] text-foreground">
                            {co.count}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>

            {/* Detailed Drill-Down Section */}
            <div className="rounded-lg border border-border bg-card overflow-hidden">
              <div className="flex flex-wrap items-center gap-3 px-4 py-3 border-b border-border bg-secondary/20">
                <div className="flex items-center gap-1 border border-border rounded overflow-hidden">
                  {[
                    { id: "track_records", label: `Customer Track Record (${detail.customer_track_records?.length || 0})`, icon: UserCheck },
                    { id: "process", label: `Process Timeline (${detail.process_timeline?.length || 0})`, icon: Activity },
                    { id: "calls", label: `Calls (${detail.calls?.length || 0})`, icon: Phone },
                    { id: "deals", label: `Deals (${detail.deals?.length || 0})`, icon: TrendingUp },
                    { id: "leads", label: `Leads (${detail.leads?.length || 0})`, icon: Users },
                    { id: "tasks", label: `Tasks (${detail.tasks?.length || 0})`, icon: CheckSquare },
                  ].map((tab) => {
                    const Icon = tab.icon;
                    return (
                      <button
                        key={tab.id}
                        onClick={() => {
                          setActiveTab(tab.id as DetailTab);
                          setTabSearch("");
                        }}
                        className={`flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-medium transition-colors cursor-pointer ${
                          activeTab === tab.id
                            ? "bg-primary text-white"
                            : "text-muted-foreground hover:text-foreground hover:bg-white/5"
                        }`}
                      >
                        <Icon size={12} />
                        {tab.label}
                      </button>
                    );
                  })}
                </div>

                {activeTab === "process" && (
                  <div className="flex items-center gap-1">
                    {[
                      { id: "all", label: "All" },
                      { id: "call", label: "Calls" },
                      { id: "lead_activity", label: "Lead Activity" },
                      { id: "audit", label: "CRM Actions" },
                      { id: "timeline", label: "Notes" },
                    ].map((f) => (
                      <button
                        key={f.id}
                        onClick={() => setProcessFilter(f.id)}
                        className={`px-2 py-1 rounded text-[10px] font-medium cursor-pointer ${
                          processFilter === f.id
                            ? "bg-primary/20 text-primary"
                            : "text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        {f.label}
                      </button>
                    ))}
                  </div>
                )}

                <div className="relative ml-auto">
                  <Search size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
                  <input
                    value={tabSearch}
                    onChange={(e) => setTabSearch(e.target.value)}
                    placeholder="Filter items..."
                    className="pl-7 pr-3 py-1 text-xs bg-background border border-border rounded text-foreground placeholder:text-muted-foreground focus:outline-none focus:border-primary w-52"
                  />
                </div>
              </div>

              <div className="p-4 max-h-[460px] overflow-auto">
                {/* Customer & Lead Track Record Tab */}
                {activeTab === "track_records" && (
                  filteredTrackRecords.length === 0 ? (
                    <div className="text-center py-10 text-xs text-muted-foreground">
                      No customer or lead track records found in this period.
                    </div>
                  ) : (
                    <table className="w-full text-xs border-collapse">
                      <thead>
                        <tr className="border-b border-border text-[10px] uppercase text-muted-foreground">
                          <th className="py-2 px-3 text-left">Customer / Lead</th>
                          <th className="py-2 px-3 text-left">Last Talked & Outcome</th>
                          <th className="py-2 px-3 text-left">Deal Progress</th>
                          <th className="py-2 px-3 text-left">Next Action & Follow-up</th>
                          <th className="py-2 px-3 text-right">History</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredTrackRecords.map((rec: any) => {
                          const discDt = formatDateTimeParts(rec.last_discussion?.timestamp);
                          const nextDt = formatDateTimeParts(rec.next_followup_date);
                          return (
                            <tr key={`${rec.kind}-${rec.id}`} className="border-b border-border/60 last:border-0 align-top">
                              <td className="py-2.5 px-3">
                                <div className="flex items-center gap-1.5">
                                  <span className="px-1.5 py-0.5 rounded bg-secondary text-[9px] font-bold uppercase text-muted-foreground">
                                    {rec.kind === "account" ? "Customer" : "Lead"}
                                  </span>
                                  <span className="font-semibold text-foreground">{rec.name}</span>
                                </div>
                                <div className="text-[10px] text-muted-foreground mt-0.5 font-mono">
                                  {rec.company ? `${rec.company} • ` : ""}
                                  {rec.phone || "No phone"}
                                </div>
                              </td>
                              <td className="py-2.5 px-3 max-w-xs">
                                {rec.last_discussion ? (
                                  <div className="space-y-0.5">
                                    <div className="flex items-center gap-1.5 flex-wrap">
                                      <span className="font-medium text-foreground">{rec.last_discussion.title}</span>
                                      {rec.last_discussion.outcome && (
                                        <span className="px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-300 text-[9px] font-semibold">
                                          {rec.last_discussion.outcome}
                                        </span>
                                      )}
                                    </div>
                                    <p className="text-[11px] text-muted-foreground line-clamp-2">
                                      {rec.last_discussion.notes}
                                    </p>
                                    {discDt && (
                                      <p className="text-[10px] font-mono text-muted-foreground/70">
                                        {discDt.date} {discDt.time}
                                      </p>
                                    )}
                                  </div>
                                ) : (
                                  <span className="text-muted-foreground">No discussion logged</span>
                                )}
                              </td>
                              <td className="py-2.5 px-3">
                                {rec.deal_stage ? (
                                  <div>
                                    <span className="px-2 py-0.5 rounded-full bg-primary/15 text-primary text-[10px] font-medium capitalize">
                                      {rec.deal_stage.replace(/_/g, " ")}
                                    </span>
                                    <div className="text-[10px] text-muted-foreground mt-1">
                                      {rec.deal_name} • {formatINR(rec.deal_amount)}
                                    </div>
                                  </div>
                                ) : (
                                  <span className="text-muted-foreground text-[11px]">No deal yet</span>
                                )}
                              </td>
                              <td className="py-2.5 px-3">
                                {rec.next_action || nextDt ? (
                                  <div className="space-y-0.5">
                                    <div className="flex items-center gap-1.5">
                                      <span className="font-medium text-foreground">
                                        {rec.next_action || "Follow-up"}
                                      </span>
                                      {rec.is_overdue && (
                                        <span className="px-1.5 py-0.5 rounded bg-rose-500 text-white text-[9px] font-bold uppercase">
                                          Overdue
                                        </span>
                                      )}
                                    </div>
                                    {nextDt && (
                                      <div className={`text-[10px] font-mono ${rec.is_overdue ? "text-rose-400" : "text-amber-300"}`}>
                                        {nextDt.date} {nextDt.time}
                                      </div>
                                    )}
                                  </div>
                                ) : (
                                  <span className="text-muted-foreground text-[11px]">Not scheduled</span>
                                )}
                              </td>
                              <td className="py-2.5 px-3 text-right">
                                <button
                                  onClick={() => setTrackRecordTarget({ kind: rec.kind, id: rec.id })}
                                  className="px-2.5 py-1 rounded bg-primary/15 text-primary hover:bg-primary/25 text-[10px] font-semibold cursor-pointer"
                                >
                                  Track Record ({rec.interactions_count || 0})
                                </button>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  )
                )}

                {/* Process Timeline Tab */}
                {activeTab === "process" && (
                  filteredProcess.length === 0 ? (
                    <div className="text-center py-10 text-xs text-muted-foreground">
                      No process activities found in this period.
                    </div>
                  ) : (
                    <div className="space-y-2.5">
                      {filteredProcess.map((ev: any) => {
                        const dt = formatDateTimeParts(ev.timestamp);
                        return (
                          <div
                            key={ev.id}
                            className="p-3 rounded-lg border border-border bg-background/50 flex items-start justify-between gap-4"
                          >
                            <div className="min-w-0">
                              <div className="flex items-center gap-2">
                                <span className="px-1.5 py-0.5 rounded text-[9px] font-bold uppercase bg-primary/15 text-primary">
                                  {ev.category.replace("_", " ")}
                                </span>
                                <span className="text-xs font-semibold text-foreground">{ev.title}</span>
                              </div>
                              <p className="text-[11px] text-muted-foreground mt-1">{ev.description}</p>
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
                  )
                )}

                {/* Calls Tab */}
                {activeTab === "calls" && (
                  filteredCalls.length === 0 ? (
                    <div className="text-center py-10 text-xs text-muted-foreground">
                      No calls logged in this period.
                    </div>
                  ) : (
                    <table className="w-full text-xs border-collapse">
                      <thead>
                        <tr className="border-b border-border text-[10px] uppercase text-muted-foreground">
                          <th className="py-2 px-3 text-left">Phone</th>
                          <th className="py-2 px-3 text-left">Type</th>
                          <th className="py-2 px-3 text-left">Lead</th>
                          <th className="py-2 px-3 text-left">Outcome</th>
                          <th className="py-2 px-3 text-right">Duration</th>
                          <th className="py-2 px-3 text-left">Notes</th>
                          <th className="py-2 px-3 text-left">Date & Time</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredCalls.map((c: any) => {
                          const dt = formatDateTimeParts(c.created_at);
                          return (
                            <tr key={c.id} className="border-b border-border/60 last:border-0">
                              <td className="py-2.5 px-3 font-mono font-semibold text-foreground">
                                {c.phone_number}
                              </td>
                              <td className="py-2.5 px-3 capitalize">{c.call_type}</td>
                              <td className="py-2.5 px-3 text-muted-foreground">{c.lead_name || "—"}</td>
                              <td className="py-2.5 px-3">
                                <span className="px-2 py-0.5 rounded bg-secondary text-[10px]">
                                  {c.outcome || "Logged"}
                                </span>
                              </td>
                              <td className="py-2.5 px-3 text-right font-mono">
                                {formatDuration(c.duration)}
                              </td>
                              <td className="py-2.5 px-3 text-muted-foreground max-w-xs truncate">
                                {c.notes || "—"}
                              </td>
                              <td className="py-2.5 px-3 font-mono text-[10px] text-muted-foreground">
                                {dt ? `${dt.date} ${dt.time}` : "—"}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  )
                )}

                {/* Deals Tab */}
                {activeTab === "deals" && (
                  filteredDeals.length === 0 ? (
                    <div className="text-center py-10 text-xs text-muted-foreground">
                      No deals found in this period.
                    </div>
                  ) : (
                    <table className="w-full text-xs border-collapse">
                      <thead>
                        <tr className="border-b border-border text-[10px] uppercase text-muted-foreground">
                          <th className="py-2 px-3 text-left">Deal Name</th>
                          <th className="py-2 px-3 text-left">Customer</th>
                          <th className="py-2 px-3 text-left">Stage</th>
                          <th className="py-2 px-3 text-right">Amount</th>
                          <th className="py-2 px-3 text-right">Prob %</th>
                          <th className="py-2 px-3 text-left">Next Action & Follow-up</th>
                          <th className="py-2 px-3 text-left">Close Date</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredDeals.map((d: any) => {
                          const nextDt = formatDateTimeParts(d.next_followup_date);
                          return (
                            <tr key={d.id} className="border-b border-border/60 last:border-0">
                              <td className="py-2.5 px-3 font-semibold text-foreground">{d.name}</td>
                              <td className="py-2.5 px-3 text-muted-foreground">{d.account_name || "—"}</td>
                              <td className="py-2.5 px-3">
                                <span
                                  className={`px-2 py-0.5 rounded-full text-[10px] font-medium capitalize ${
                                    d.stage === "closed_won"
                                      ? "bg-emerald-500/15 text-emerald-400"
                                      : d.stage === "closed_lost"
                                      ? "bg-rose-500/15 text-rose-400"
                                      : "bg-primary/15 text-primary"
                                  }`}
                                >
                                  {d.stage.replace(/_/g, " ")}
                                </span>
                              </td>
                              <td className="py-2.5 px-3 text-right font-mono font-semibold text-foreground">
                                {formatINR(d.amount)}
                              </td>
                              <td className="py-2.5 px-3 text-right font-mono text-muted-foreground">
                                {d.probability != null ? `${d.probability}%` : "—"}
                              </td>
                              <td className="py-2.5 px-3">
                                {d.next_action ? (
                                  <div>
                                    <div className="text-foreground font-medium">{d.next_action}</div>
                                    {nextDt && (
                                      <div className="text-[10px] font-mono text-amber-300">
                                        {nextDt.date} {nextDt.time}
                                      </div>
                                    )}
                                  </div>
                                ) : (
                                  <span className="text-muted-foreground">—</span>
                                )}
                              </td>
                              <td className="py-2.5 px-3 font-mono text-[11px] text-muted-foreground">
                                {d.close_date || "—"}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  )
                )}

                {/* Leads Tab */}
                {activeTab === "leads" && (
                  filteredLeads.length === 0 ? (
                    <div className="text-center py-10 text-xs text-muted-foreground">
                      No leads found in this period.
                    </div>
                  ) : (
                    <table className="w-full text-xs border-collapse">
                      <thead>
                        <tr className="border-b border-border text-[10px] uppercase text-muted-foreground">
                          <th className="py-2 px-3 text-left">Lead</th>
                          <th className="py-2 px-3 text-left">Phone</th>
                          <th className="py-2 px-3 text-left">Status</th>
                          <th className="py-2 px-3 text-left">Assignment</th>
                          <th className="py-2 px-3 text-left">Created Date & Time</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredLeads.map((l: any) => {
                          const dt = formatDateTimeParts(l.created_at);
                          const unchecked = l.is_assignment_checked === false;
                          return (
                            <tr
                              key={l.id}
                              className={`border-b border-border/60 last:border-0 ${
                                unchecked ? "bg-yellow-500/10" : ""
                              }`}
                            >
                              <td className="py-2.5 px-3">
                                <div className="font-semibold text-foreground">{l.full_name}</div>
                                <div className="text-[10px] text-muted-foreground">{l.company || "—"}</div>
                              </td>
                              <td className="py-2.5 px-3 font-mono">{l.phone || "—"}</td>
                              <td className="py-2.5 px-3 capitalize">{l.status.replace(/_/g, " ")}</td>
                              <td className="py-2.5 px-3">
                                {unchecked ? (
                                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-yellow-500 text-black text-[10px] font-bold">
                                    <BellRing size={9} />
                                    {l.is_callback_reminder ? "Callback Pending" : "Unchecked"}
                                  </span>
                                ) : (
                                  <span className="text-emerald-400 text-[11px]">Checked</span>
                                )}
                              </td>
                              <td className="py-2.5 px-3 font-mono text-[10px] text-muted-foreground">
                                {dt ? `${dt.date} ${dt.time}` : "—"}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  )
                )}

                {/* Tasks Tab */}
                {activeTab === "tasks" && (
                  filteredTasks.length === 0 ? (
                    <div className="text-center py-10 text-xs text-muted-foreground">
                      No tasks found in this period.
                    </div>
                  ) : (
                    <table className="w-full text-xs border-collapse">
                      <thead>
                        <tr className="border-b border-border text-[10px] uppercase text-muted-foreground">
                          <th className="py-2 px-3 text-left">Title</th>
                          <th className="py-2 px-3 text-left">Type</th>
                          <th className="py-2 px-3 text-left">Priority</th>
                          <th className="py-2 px-3 text-left">Status</th>
                          <th className="py-2 px-3 text-left">Due Date</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredTasks.map((t: any) => {
                          const dt = formatDateTimeParts(t.due_date);
                          return (
                            <tr key={t.id} className="border-b border-border/60 last:border-0">
                              <td className="py-2.5 px-3 font-semibold text-foreground">{t.title}</td>
                              <td className="py-2.5 px-3 capitalize">{t.task_type.replace(/_/g, " ")}</td>
                              <td className="py-2.5 px-3 capitalize">{t.priority}</td>
                              <td className="py-2.5 px-3 capitalize">{t.status.replace(/_/g, " ")}</td>
                              <td className="py-2.5 px-3 font-mono text-[10px] text-muted-foreground">
                                {dt ? `${dt.date} ${dt.time}` : "—"}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  )
                )}
              </div>
            </div>
          </>
        ) : (
          <div className="text-center py-20 text-sm text-muted-foreground">
            Select a Sales Executive above to view their detailed report.
          </div>
        )}
      </div>

      {trackRecordTarget && (
        <TrackRecordModal
          kind={trackRecordTarget.kind}
          entityId={trackRecordTarget.id}
          onClose={() => setTrackRecordTarget(null)}
          onUpdated={() => {
            loadTeam();
            loadDetail();
          }}
        />
      )}
    </div>
  );
}
