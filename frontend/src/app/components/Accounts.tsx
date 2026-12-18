import { useState, useEffect, useCallback } from "react";
import { useSearchParams } from "react-router";
import {
  Search,
  Plus,
  Building2,
  Edit2,
  Calendar,
  BellRing,
  CheckCircle2,
  MessageSquare,
  AlertTriangle,
  Send,
  Phone,
  TrendingUp,
} from "lucide-react";
import { accountsAPI, leadsAPI, usersAPI, productsAPI } from "../../lib/api";
import { getUser } from "../../lib/auth";
import { formatDateTimeParts } from "../../lib/date";
import { Customer360Modal } from "./Customer360Modal";
import { TrackRecordModal } from "./TrackRecordModal";
import { PaginationBar } from "./PaginationBar";

const STAGE_LABELS: Record<string, string> = {
  prospecting: "Prospecting",
  qualification: "Qualification",
  needs_analysis: "Needs Analysis",
  value_proposition: "Value Prop",
  proposal: "Proposal",
  negotiation: "Negotiation",
  closed_won: "Closed Won",
  closed_lost: "Closed Lost",
};

export function Accounts() {
  const [searchParams, setSearchParams] = useSearchParams();
  const currentUser = getUser();
  const currentRole = (currentUser?.role || "").toLowerCase();
  const isAdminOrManager =
    currentRole.includes("admin") ||
    currentRole === "system administrator" ||
    currentRole === "sales manager";

  const [accounts, setAccounts] = useState<any[]>([]);
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [totalPages, setTotalPages] = useState(1);
  const [loading, setLoading] = useState(true);
  const [total, setTotal] = useState(0);
  const [statusFilter, setStatusFilter] = useState<string>(() => {
    const tab = searchParams.get("tab");
    if (tab === "new_assigned" || tab === "callback_reminder") return tab;
    return "All";
  });
  const [newAssignedCount, setNewAssignedCount] = useState(0);
  const [callbackReminderCount, setCallbackReminderCount] = useState(0);
  const [checkingId, setCheckingId] = useState<string | null>(null);

  const [selectedAccount, setSelectedAccount] = useState<any | null>(null);
  const [trackRecordAccountId, setTrackRecordAccountId] = useState<string | null>(null);

  const [isAddModalOpen, setIsAddModalOpen] = useState(false);
  const [isEditModalOpen, setIsEditModalOpen] = useState(false);
  const [users, setUsers] = useState<any[]>([]);
  const [products, setProducts] = useState<any[]>([]);

  // Duplicate phone warning & Callback Reminder states
  const [addDuplicateMatches, setAddDuplicateMatches] = useState<any[]>([]);
  const [checkingDuplicate, setCheckingDuplicate] = useState(false);
  const [sendingReminderId, setSendingReminderId] = useState<string | null>(null);
  const [reminderModalAccount, setReminderModalAccount] = useState<any | null>(null);
  const [reminderNote, setReminderNote] = useState("");

  const getInitialFormState = () => ({
    name: "",
    contact_name: "",
    type: "prospect",
    industry: "manufacturing",
    phone: "",
    email: "",
    gst_number: "",
    billing_city: "",
    billing_state: "",
    source: "exhibition",
    product_of_interest: "",
    owner_id: "",
  });

  const [addFormData, setAddFormData] = useState(getInitialFormState());
  const [editFormData, setEditFormData] = useState<any>(null);

  const loadUsers = useCallback(async () => {
    try {
      const res = await usersAPI.list();
      setUsers(res.data || []);
    } catch (err) {
      console.error("Failed to load users:", err);
    }
  }, []);

  const loadProducts = useCallback(async () => {
    try {
      const res = await productsAPI.list(1, 100);
      setProducts(res.data.items || []);
    } catch (err) {
      console.error("Failed to load products:", err);
    }
  }, []);

  const loadNewAssignedCount = useCallback(async () => {
    try {
      if (isAdminOrManager) {
        const [newRes, cbRes] = await Promise.all([
          accountsAPI.list(1, 1, { is_assignment_checked: false }),
          accountsAPI.list(1, 1, { is_callback_reminder: true }),
        ]);
        setNewAssignedCount(newRes.data.total || 0);
        setCallbackReminderCount(cbRes.data.total || 0);
      } else {
        const res = await accountsAPI.newAssigned();
        const list = Array.isArray(res.data) ? res.data : [];
        setNewAssignedCount(list.length);
        setCallbackReminderCount(list.filter((a: any) => a.is_callback_reminder).length);
      }
    } catch (err) {
      console.error("Failed to load new assigned customer count:", err);
    }
  }, [isAdminOrManager]);

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedSearch(search.trim());
      setPage(1);
    }, 300);
    return () => clearTimeout(t);
  }, [search]);

  const loadAccounts = useCallback(async () => {
    try {
      setLoading(true);
      const extraParams: Record<string, string | boolean> = {};
      if (statusFilter === "new_assigned") {
        extraParams.is_assignment_checked = false;
      } else if (statusFilter === "callback_reminder") {
        extraParams.is_callback_reminder = true;
      } else if (statusFilter === "prospect" || statusFilter === "customer") {
        extraParams.type = statusFilter;
      }
      if (debouncedSearch) {
        extraParams.search = debouncedSearch;
      }
      const res = await accountsAPI.list(page, pageSize, extraParams);
      setAccounts(res.data.items || []);
      setTotal(res.data.total || 0);
      setTotalPages(res.data.pages || 1);
    } catch (err) {
      console.error("Failed to load accounts:", err);
    } finally {
      setLoading(false);
    }
  }, [statusFilter, page, pageSize, debouncedSearch]);

  useEffect(() => {
    const tab = searchParams.get("tab");
    if (tab === "new_assigned" || tab === "callback_reminder") {
      setStatusFilter(tab);
      setPage(1);
    }
  }, [searchParams]);

  useEffect(() => {
    loadAccounts();
    loadNewAssignedCount();
  }, [loadAccounts, loadNewAssignedCount]);

  useEffect(() => {
    loadUsers();
    loadProducts();
    const handleRefresh = () => {
      loadAccounts();
      loadNewAssignedCount();
    };
    window.addEventListener("customers-assignment-updated", handleRefresh);
    return () => {
      window.removeEventListener("customers-assignment-updated", handleRefresh);
    };
  }, [loadUsers, loadProducts, loadAccounts, loadNewAssignedCount]);

  useEffect(() => {
    if (!isAddModalOpen) {
      setAddDuplicateMatches([]);
      setCheckingDuplicate(false);
      return;
    }
    const digits = addFormData.phone.replace(/\D/g, "");
    if (digits.length < 5) {
      setAddDuplicateMatches([]);
      return;
    }
    let active = true;
    const timer = setTimeout(async () => {
      try {
        setCheckingDuplicate(true);
        const res = await accountsAPI.checkDuplicatePhone(addFormData.phone.trim());
        if (active) {
          setAddDuplicateMatches(res.data?.matches || []);
        }
      } catch (err) {
        console.error("Failed to check duplicate customer phone:", err);
      } finally {
        if (active) setCheckingDuplicate(false);
      }
    }, 350);

    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [isAddModalOpen, addFormData.phone]);

  const handleEditClick = (e: React.MouseEvent, acc: any) => {
    e.stopPropagation();
    setEditFormData({ ...acc });
    setIsEditModalOpen(true);
  };

  const handleEditAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editFormData) return;
    try {
      const payload = { ...editFormData };
      delete payload.id;
      delete payload.created_at;
      delete payload.updated_at;
      delete payload.owner;
      delete payload.last_discussion_note;
      delete payload.last_discussion_outcome;
      delete payload.last_discussion_at;
      delete payload.active_deal_name;
      delete payload.active_deal_stage;
      delete payload.active_deal_amount;
      delete payload.next_action;
      delete payload.next_followup_date;
      delete payload.is_followup_overdue;
      delete payload.interactions_count;
      delete payload.is_assignment_checked;
      delete payload.assigned_at;
      delete payload.assignment_checked_at;
      delete payload.is_callback_reminder;
      delete payload.reminder_note;
      if (!payload.owner_id) delete payload.owner_id;
      if (!payload.email) delete payload.email;

      await accountsAPI.update(editFormData.id, payload);
      setIsEditModalOpen(false);
      setEditFormData(null);
      await loadAccounts();
      await loadNewAssignedCount();
      window.dispatchEvent(new CustomEvent("customers-assignment-updated"));
    } catch (err: any) {
      console.error(err);
      const errMsg = err.response?.data?.detail || "Failed to update customer";
      alert(errMsg);
    }
  };

  const handleAddAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const payload = { ...addFormData };
      if (!payload.owner_id) delete (payload as any).owner_id;
      if (!payload.email) delete (payload as any).email;
      await accountsAPI.create(payload);
      setIsAddModalOpen(false);
      setAddDuplicateMatches([]);
      setAddFormData(getInitialFormState());
      await loadAccounts();
      await loadNewAssignedCount();
      window.dispatchEvent(new CustomEvent("customers-assignment-updated"));
    } catch (err: any) {
      console.error(err);
      const errMsg = err.response?.data?.detail || "Failed to add customer";
      alert(errMsg);
    }
  };

  const handleCheckAssignment = async (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    try {
      setCheckingId(id);
      await accountsAPI.checkAssignment(id);
      await loadAccounts();
      await loadNewAssignedCount();
      window.dispatchEvent(new CustomEvent("customers-assignment-updated"));
    } catch (err: any) {
      console.error("Failed to check customer assignment:", err);
      alert(err.response?.data?.detail || "Failed to mark customer as checked.");
    } finally {
      setCheckingId(null);
    }
  };

  const handleCompleteCallback = async (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    try {
      setCheckingId(id);
      await accountsAPI.completeCallback(id);
      await loadAccounts();
      await loadNewAssignedCount();
      window.dispatchEvent(new CustomEvent("customers-assignment-updated"));
    } catch (err: any) {
      console.error("Failed to complete customer callback reminder:", err);
      alert(err.response?.data?.detail || "Failed to complete callback reminder.");
    } finally {
      setCheckingId(null);
    }
  };

  const handleSendCallbackReminder = async (
    recordId: string,
    entityType: string = "account",
    note?: string,
    executiveName?: string
  ) => {
    try {
      setSendingReminderId(recordId);
      if (entityType === "lead") {
        await leadsAPI.sendCallbackReminder(recordId, note);
        window.dispatchEvent(new CustomEvent("leads-assignment-updated"));
      } else {
        await accountsAPI.sendCallbackReminder(recordId, note);
      }
      setIsAddModalOpen(false);
      setReminderModalAccount(null);
      setReminderNote("");
      setAddDuplicateMatches([]);
      await loadAccounts();
      await loadNewAssignedCount();
      window.dispatchEvent(new CustomEvent("customers-assignment-updated"));
      alert(`Callback reminder sent to ${executiveName || "the assigned Sales Executive"}!`);
    } catch (err: any) {
      console.error("Failed to send callback reminder:", err);
      alert(err.response?.data?.detail || "Failed to send callback reminder.");
    } finally {
      setSendingReminderId(null);
    }
  };

  const handleFilterChange = (nextFilter: string) => {
    setStatusFilter(nextFilter);
    setPage(1);
    if (nextFilter === "new_assigned" || nextFilter === "callback_reminder") {
      setSearchParams({ tab: nextFilter });
    } else if (searchParams.get("tab")) {
      setSearchParams({});
    }
  };

  const filtered = accounts.filter((a) => {
    const typeLower = (a.type || "prospect").toLowerCase();
    const matchesTab =
      statusFilter === "All"
        ? true
        : statusFilter === "new_assigned"
        ? a.is_assignment_checked === false
        : statusFilter === "callback_reminder"
        ? a.is_callback_reminder === true
        : statusFilter === "followup_due"
        ? Boolean(a.next_followup_date)
        : typeLower === statusFilter;

    if (!matchesTab) return false;

    const q = search.trim().toLowerCase();
    if (!q) return true;
    const cleanQ = q.replace(/\D/g, "");
    const cleanPhone = (a.phone || "").replace(/\D/g, "");

    return (
      a.name?.toLowerCase().includes(q) ||
      a.contact_name?.toLowerCase().includes(q) ||
      a.email?.toLowerCase().includes(q) ||
      a.phone?.toLowerCase().includes(q) ||
      (cleanQ.length > 2 && cleanPhone.includes(cleanQ)) ||
      a.gst_number?.toLowerCase().includes(q) ||
      a.pan_number?.toLowerCase().includes(q) ||
      a.billing_city?.toLowerCase().includes(q) ||
      a.billing_state?.toLowerCase().includes(q) ||
      a.billing_street?.toLowerCase().includes(q) ||
      a.billing_pincode?.toLowerCase().includes(q) ||
      a.product_of_interest?.toLowerCase().includes(q) ||
      a.source?.toLowerCase().includes(q) ||
      a.type?.toLowerCase().includes(q) ||
      a.last_discussion_note?.toLowerCase().includes(q) ||
      a.active_deal_name?.toLowerCase().includes(q) ||
      a.next_action?.toLowerCase().includes(q)
    );
  });

  const filterTabs = [
    { id: "All", label: "All" },
    { id: "new_assigned", label: "New Assigned" },
    { id: "callback_reminder", label: "Callback Reminder" },
    { id: "followup_due", label: "Follow-up Due" },
    { id: "prospect", label: "Prospect" },
    { id: "customer", label: "Customer" },
  ];

  return (
    <div className="flex flex-col h-full" style={{ fontFamily: "var(--font-sans)" }}>
      <div className="flex flex-wrap items-center gap-3 px-6 py-4 border-b border-border shrink-0">
        <div className="relative">
          <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search customers, phone, deal, next step…"
            className="pl-8 pr-3 py-1.5 text-xs bg-secondary/40 border border-border rounded text-foreground placeholder:text-muted-foreground focus:outline-none focus:border-primary/50 transition-colors w-72"
          />
        </div>

        <div className="flex items-center gap-1 border border-border rounded overflow-hidden">
          {filterTabs.map((t) => (
            <button
              key={t.id}
              onClick={() => handleFilterChange(t.id)}
              className={`px-2.5 py-1.5 text-[11px] font-medium transition-colors flex items-center gap-1.5 cursor-pointer ${
                statusFilter === t.id
                  ? t.id === "new_assigned"
                    ? "bg-yellow-500 text-black font-semibold"
                    : t.id === "callback_reminder"
                    ? "bg-orange-500 text-white font-semibold"
                    : "bg-primary text-white"
                  : t.id === "new_assigned" && newAssignedCount > 0
                  ? "text-yellow-400 bg-yellow-500/10 hover:bg-yellow-500/20"
                  : t.id === "callback_reminder" && callbackReminderCount > 0
                  ? "text-orange-400 bg-orange-500/10 hover:bg-orange-500/20"
                  : "text-muted-foreground hover:text-foreground hover:bg-white/5"
              }`}
            >
              <span>{t.label}</span>
              {t.id === "new_assigned" && newAssignedCount > 0 && (
                <span
                  className={`px-1.5 py-0.2 rounded-full text-[9px] font-mono font-bold ${
                    statusFilter === "new_assigned"
                      ? "bg-black/20 text-black"
                      : "bg-yellow-500 text-black"
                  }`}
                >
                  {newAssignedCount}
                </span>
              )}
              {t.id === "callback_reminder" && callbackReminderCount > 0 && (
                <span
                  className={`px-1.5 py-0.2 rounded-full text-[9px] font-mono font-bold ${
                    statusFilter === "callback_reminder"
                      ? "bg-black/20 text-white"
                      : "bg-orange-500 text-white"
                  }`}
                >
                  {callbackReminderCount}
                </span>
              )}
            </button>
          ))}
        </div>

        <div className="ml-auto flex items-center gap-2">
          <span className="text-[11px] font-mono text-muted-foreground">{total} customers</span>
          <button
            onClick={() => setIsAddModalOpen(true)}
            className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium bg-primary text-white rounded hover:bg-primary/90 transition-colors cursor-pointer"
          >
            <Plus size={12} /> Add Customer
          </button>
        </div>
      </div>

      <div className="flex-1 flex overflow-hidden">
        <div className="flex-1 overflow-auto">
          {loading ? (
            <div className="flex items-center justify-center py-24">
              <span className="w-5 h-5 border-2 border-primary/30 border-t-primary rounded-full animate-spin" />
            </div>
          ) : (
            <div className="min-w-max">
              <table className="w-full text-xs border-collapse">
                <thead className="sticky top-0 z-10">
                  <tr className="bg-card border-b border-border">
                    <th className="px-3 py-2.5 text-left text-[10px] font-semibold text-muted-foreground uppercase tracking-wider w-12">#</th>
                    <th className="px-4 py-2.5 text-left text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">Company & Contact</th>
                    <th className="px-3 py-2.5 text-left text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">Phone / Location</th>
                    <th className="px-3 py-2.5 text-left text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">Type & Assignee</th>
                    <th className="px-3 py-2.5 text-left text-[10px] font-semibold text-muted-foreground uppercase tracking-wider w-56">Last Discussion</th>
                    <th className="px-3 py-2.5 text-left text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">Deal Progress</th>
                    <th className="px-3 py-2.5 text-left text-[10px] font-semibold text-muted-foreground uppercase tracking-wider w-48">Next Step & Follow-up</th>
                    <th className="px-3 py-2.5 text-left text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">GST / Product</th>
                    <th className="px-3 py-2.5 text-left text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">Date & Time</th>
                    <th className="px-4 py-2.5 text-right text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((acc, idx) => {
                    const rowIndex = (page - 1) * pageSize + idx + 1;
                    const assignedUser = users.find((u) => u.id === acc.owner_id);
                    const assigneeName = assignedUser
                      ? `${assignedUser.first_name} ${assignedUser.last_name || ""}`.trim()
                      : acc.owner
                      ? `${acc.owner.first_name || ""} ${acc.owner.last_name || ""}`.trim()
                      : "Unassigned";
                    const isNewAssigned = acc.is_assignment_checked === false;
                    const isCallbackReminder = acc.is_callback_reminder === true;
                    const isOwnerOrAdmin = acc.owner_id === currentUser?.id || isAdminOrManager;
                    const canCheck = isNewAssigned && isOwnerOrAdmin;
                    const canCompleteCallback = !isNewAssigned && isCallbackReminder && isOwnerOrAdmin;
                    const dt = formatDateTimeParts(acc.created_at);
                    const lastDt = formatDateTimeParts(acc.last_discussion_at);
                    const followDt = formatDateTimeParts(acc.next_followup_date);

                    return (
                      <tr
                        key={acc.id}
                        onClick={() => setSelectedAccount(acc)}
                        className={
                          isNewAssigned
                            ? "cursor-pointer border-b border-yellow-500/30 bg-yellow-500/15 hover:bg-yellow-500/20 border-l-4 border-l-yellow-400 transition-colors align-top"
                            : isCallbackReminder
                            ? "cursor-pointer border-b border-orange-500/30 bg-orange-500/15 hover:bg-orange-500/20 border-l-4 border-l-orange-500 transition-colors align-top"
                            : "cursor-pointer border-b border-border hover:bg-white/[0.02] transition-colors align-top"
                        }
                      >
                        <td className="px-3 py-2.5 font-mono text-[11px] text-muted-foreground select-none">
                          {rowIndex}
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="flex items-start gap-2.5">
                            <div
                              className={`w-7 h-7 rounded flex items-center justify-center shrink-0 mt-0.5 ${
                                isNewAssigned
                                  ? "bg-yellow-500/25 text-yellow-300 border border-yellow-400/50"
                                  : isCallbackReminder
                                  ? "bg-orange-500/25 text-orange-300 border border-orange-400/50"
                                  : "bg-primary/10 text-primary"
                              }`}
                            >
                              <Building2 size={13} />
                            </div>
                            <div>
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <span className="font-semibold text-foreground">{acc.name}</span>
                                {isNewAssigned && (
                                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-yellow-500 text-black text-[9px] font-bold uppercase tracking-wide">
                                    <BellRing size={9} /> New Assigned
                                  </span>
                                )}
                                {isCallbackReminder && (
                                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-orange-500 text-white text-[9px] font-bold uppercase tracking-wide">
                                    <Phone size={9} /> Callback Reminder
                                  </span>
                                )}
                              </div>
                              <p className="text-[11px] text-muted-foreground mt-0.5">
                                {acc.contact_name || "—"}
                              </p>
                              {isCallbackReminder && acc.reminder_note && (
                                <p className="text-[10px] font-medium text-orange-400 mt-0.5 line-clamp-2">
                                  Callback: {acc.reminder_note}
                                </p>
                              )}
                            </div>
                          </div>
                        </td>

                        <td className="px-3 py-2.5">
                          <div className="flex flex-col gap-0.5">
                            {acc.phone ? (
                              <a
                                href={`tel:${acc.phone}`}
                                onClick={(e) => e.stopPropagation()}
                                className={`inline-flex items-center gap-1 font-mono text-[11px] transition-colors ${
                                  isNewAssigned
                                    ? "text-yellow-300 font-semibold hover:text-yellow-200"
                                    : isCallbackReminder
                                    ? "text-orange-300 font-semibold hover:text-orange-200"
                                    : "text-foreground hover:text-primary"
                                }`}
                              >
                                <Phone size={10} /> {acc.phone}
                              </a>
                            ) : (
                              <span className="text-foreground">—</span>
                            )}
                            {acc.email && (
                              <span className="text-[10px] text-muted-foreground truncate max-w-[150px]">
                                {acc.email}
                              </span>
                            )}
                            {acc.billing_city && (
                              <span className="text-[10px] text-muted-foreground/80">
                                {acc.billing_city}
                                {acc.billing_state ? `, ${acc.billing_state}` : ""}
                              </span>
                            )}
                          </div>
                        </td>

                        <td className="px-3 py-2.5">
                          <div className="flex flex-col gap-1 items-start">
                            <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-medium bg-primary/10 text-primary capitalize">
                              {acc.type || "prospect"}
                            </span>
                            <span className="text-[11px] text-muted-foreground">{assigneeName}</span>
                          </div>
                        </td>

                        <td className="px-3 py-2.5 max-w-[230px]">
                          {acc.last_discussion_note ? (
                            <div className="space-y-0.5">
                              <p className="text-[11px] text-foreground line-clamp-2" title={acc.last_discussion_note}>
                                {acc.last_discussion_note}
                              </p>
                              <div className="flex items-center gap-1.5 flex-wrap text-[10px] text-muted-foreground">
                                {acc.last_discussion_outcome && (
                                  <span className="px-1.5 py-0.2 rounded bg-secondary text-foreground capitalize">
                                    {acc.last_discussion_outcome.replace("_", " ")}
                                  </span>
                                )}
                                {lastDt && <span>{lastDt.date}</span>}
                                {(acc.interactions_count || 0) > 0 && (
                                  <span className="text-primary font-mono">
                                    ({acc.interactions_count} logs)
                                  </span>
                                )}
                              </div>
                            </div>
                          ) : (
                            <span className="text-[11px] text-muted-foreground italic">No talks logged yet</span>
                          )}
                        </td>

                        <td className="px-3 py-2.5">
                          {acc.active_deal_name ? (
                            <div className="space-y-0.5">
                              <p className="font-medium text-foreground truncate max-w-[140px]" title={acc.active_deal_name}>
                                {acc.active_deal_name}
                              </p>
                              <div className="flex items-center gap-1.5">
                                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-primary/15 text-primary text-[10px] font-medium">
                                  <TrendingUp size={10} />
                                  {STAGE_LABELS[acc.active_deal_stage] || acc.active_deal_stage}
                                </span>
                                <span className="font-mono text-[10px] text-emerald-400 font-semibold">
                                  ₹{Number(acc.active_deal_amount || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}
                                </span>
                              </div>
                            </div>
                          ) : (
                            <span className="text-[11px] text-muted-foreground">—</span>
                          )}
                        </td>

                        <td className="px-3 py-2.5 max-w-[200px]">
                          {acc.next_action || acc.next_followup_date ? (
                            <div className="space-y-0.5">
                              <p className="text-[11px] font-medium text-foreground line-clamp-1">
                                {acc.next_action || "Scheduled Follow-up"}
                              </p>
                              {followDt && (
                                <p
                                  className={`text-[10px] font-mono ${
                                    acc.is_followup_overdue
                                      ? "text-rose-400 font-bold"
                                      : "text-emerald-400"
                                  }`}
                                >
                                  {acc.is_followup_overdue ? "Overdue: " : "Due: "}
                                  {followDt.date} {followDt.time}
                                </p>
                              )}
                            </div>
                          ) : (
                            <span className="text-[11px] text-muted-foreground">No follow-up set</span>
                          )}
                        </td>

                        <td className="px-3 py-2.5">
                          <div className="flex flex-col gap-0.5">
                            <span className="font-mono text-[11px] text-primary font-semibold">
                              {acc.gst_number || "—"}
                            </span>
                            <span className="text-[10px] text-foreground truncate max-w-[120px]">
                              {acc.product_of_interest || "—"}
                            </span>
                            <span className="text-[10px] text-muted-foreground capitalize">
                              {acc.source?.replace("_", " ") || "—"}
                            </span>
                          </div>
                        </td>

                        <td className="px-3 py-2.5">
                          {dt ? (
                            <div className="flex items-start gap-1.5 font-mono text-[11px] text-muted-foreground">
                              <Calendar size={11} className="shrink-0 mt-0.5" />
                              <div className="flex flex-col">
                                <span>{dt.date}</span>
                                <span className="text-[10px] text-muted-foreground/70 uppercase">{dt.time}</span>
                              </div>
                            </div>
                          ) : (
                            <span className="text-[11px] font-mono text-muted-foreground">—</span>
                          )}
                        </td>

                        <td className="px-4 py-2.5 text-right" onClick={(e) => e.stopPropagation()}>
                          <div className="flex items-center justify-end gap-1.5">
                            <button
                              onClick={() => setTrackRecordAccountId(acc.id)}
                              className="inline-flex items-center gap-1 px-2 py-1 bg-primary/10 hover:bg-primary/20 border border-primary/20 text-primary rounded text-[10px] font-medium transition-colors cursor-pointer"
                              title="Open Customer Track Record, log call/talk & schedule next follow-up"
                            >
                              <MessageSquare size={10} /> Track
                            </button>
                            {canCheck && (
                              <button
                                onClick={(e) => handleCheckAssignment(e, acc.id)}
                                disabled={checkingId === acc.id}
                                className="inline-flex items-center gap-1 px-2 py-1 bg-yellow-500 hover:bg-yellow-400 text-black rounded text-[10px] font-semibold transition-colors disabled:opacity-50 cursor-pointer"
                                title="Mark assigned customer / reminder as checked"
                              >
                                <CheckCircle2 size={10} />
                                {checkingId === acc.id ? "..." : "Check"}
                              </button>
                            )}
                            {canCompleteCallback && (
                              <button
                                onClick={(e) => handleCompleteCallback(e, acc.id)}
                                disabled={checkingId === acc.id}
                                className="inline-flex items-center gap-1 px-2 py-1 bg-orange-500 hover:bg-orange-400 text-white rounded text-[10px] font-semibold transition-colors disabled:opacity-50 cursor-pointer"
                                title="Mark callback reminder as completed"
                              >
                                <CheckCircle2 size={10} />
                                {checkingId === acc.id ? "..." : "Call Done"}
                              </button>
                            )}
                            {isAdminOrManager && acc.owner_id && (
                              <button
                                onClick={() => {
                                  setReminderModalAccount(acc);
                                  setReminderNote("");
                                }}
                                className="inline-flex items-center gap-1 px-2 py-1 bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/30 text-amber-400 rounded text-[10px] font-medium transition-colors cursor-pointer"
                                title="Send Callback Reminder to assigned Sales Executive"
                              >
                                <Send size={10} /> Remind
                              </button>
                            )}
                            <button
                              onClick={(e) => handleEditClick(e, acc)}
                              className="p-1.5 text-muted-foreground hover:text-primary hover:bg-white/5 rounded transition-colors cursor-pointer"
                              title="Edit Customer"
                            >
                              <Edit2 size={13} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {!loading && filtered.length === 0 && (
            <div className="flex flex-col items-center justify-center py-24 text-center">
              <Building2 size={32} className="text-muted-foreground/30 mb-3" />
              <p className="text-sm font-medium text-muted-foreground">No customers found</p>
            </div>
          )}

          <PaginationBar
            page={page}
            totalPages={totalPages}
            pageSize={pageSize}
            total={total}
            itemLabel="customers"
            onPageChange={setPage}
            onPageSizeChange={(nextSize) => {
              setPageSize(nextSize);
              setPage(1);
            }}
          />
        </div>

        {/* Customer 360 Modal */}
        {selectedAccount && (
          <Customer360Modal
            account={selectedAccount}
            users={users}
            onClose={() => {
              setSelectedAccount(null);
              loadAccounts();
            }}
          />
        )}
      </div>

      {/* Customer Track Record Modal */}
      {trackRecordAccountId && (
        <TrackRecordModal
          kind="account"
          entityId={trackRecordAccountId}
          onClose={() => setTrackRecordAccountId(null)}
          onUpdated={() => {
            loadAccounts();
            loadNewAssignedCount();
            window.dispatchEvent(new CustomEvent("customers-assignment-updated"));
          }}
        />
      )}

      {/* Send Callback Reminder Modal (for existing Customers) */}
      {reminderModalAccount && (
        <div className="fixed inset-0 bg-background/80 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="bg-card border border-amber-500/40 rounded-lg shadow-xl w-full max-w-md overflow-hidden">
            <div className="flex items-center justify-between px-5 py-3.5 border-b border-amber-500/30 bg-amber-500/10">
              <h3 className="text-sm font-semibold text-foreground flex items-center gap-2">
                <Send size={14} className="text-amber-400" />
                Send Callback Reminder
              </h3>
              <button
                onClick={() => setReminderModalAccount(null)}
                className="text-muted-foreground hover:text-foreground cursor-pointer"
              >
                ✕
              </button>
            </div>
            <div className="p-5 space-y-4">
              <div className="p-3 rounded bg-secondary/40 border border-border text-xs space-y-1">
                <p className="font-semibold text-foreground">
                  Customer: {reminderModalAccount.name}
                  {reminderModalAccount.phone ? ` (${reminderModalAccount.phone})` : ""}
                </p>
                <p className="text-muted-foreground">
                  Executive:{" "}
                  {users.find((u) => u.id === reminderModalAccount.owner_id)?.first_name ||
                    reminderModalAccount.owner?.first_name ||
                    "Assigned Executive"}
                </p>
              </div>
              <div className="flex flex-col gap-1.5">
                <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">
                  Reminder Note
                </label>
                <textarea
                  rows={3}
                  value={reminderNote}
                  onChange={(e) => setReminderNote(e.target.value)}
                  placeholder="Instructions for calling back this customer..."
                  className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-amber-500 text-foreground"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2 border-t border-border">
                <button
                  type="button"
                  onClick={() => setReminderModalAccount(null)}
                  className="px-3 py-1.5 text-xs font-medium text-foreground hover:bg-secondary rounded cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={sendingReminderId === reminderModalAccount.id}
                  onClick={() => {
                    const owner = users.find((u) => u.id === reminderModalAccount.owner_id);
                    const ownerName = owner
                      ? `${owner.first_name} ${owner.last_name || ""}`.trim()
                      : undefined;
                    handleSendCallbackReminder(
                      reminderModalAccount.id,
                      "account",
                      reminderNote.trim() || undefined,
                      ownerName
                    );
                  }}
                  className="inline-flex items-center gap-1.5 px-4 py-1.5 text-xs font-semibold bg-amber-500 hover:bg-amber-400 text-black rounded transition-colors disabled:opacity-50 cursor-pointer"
                >
                  <Send size={12} />
                  {sendingReminderId === reminderModalAccount.id
                    ? "Sending..."
                    : "Send Callback Reminder"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Add Customer Modal */}
      {isAddModalOpen && (
        <div className="fixed inset-0 bg-background/80 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="bg-card border border-border rounded-lg shadow-lg w-full max-w-lg overflow-hidden animate-in fade-in zoom-in-95 duration-200 max-h-[90vh] flex flex-col">
            <div className="flex items-center justify-between px-6 py-4 border-b border-border bg-muted/30">
              <h3 className="text-sm font-semibold text-foreground">New Customer</h3>
              <button onClick={() => setIsAddModalOpen(false)} className="text-muted-foreground hover:text-foreground transition-colors">
                ✕
              </button>
            </div>
            <form onSubmit={handleAddAccount} className="p-6 flex-1 overflow-y-auto flex flex-col gap-4">
              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Company Name</label>
                  <input required value={addFormData.name} onChange={(e) => setAddFormData({ ...addFormData, name: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="Keya Industries" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Customer Name (Contact Person)</label>
                  <input required value={addFormData.contact_name} onChange={(e) => setAddFormData({ ...addFormData, contact_name: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="Rakesh Patel" />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Company Type</label>
                  <select value={addFormData.type} onChange={(e) => setAddFormData({ ...addFormData, type: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground capitalize">
                    {["prospect", "customer", "partner", "vendor"].map((t) => (
                      <option key={t} value={t}>{t}</option>
                    ))}
                  </select>
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">GST Number</label>
                  <input value={addFormData.gst_number} onChange={(e) => setAddFormData({ ...addFormData, gst_number: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground font-mono" placeholder="24AAECK0154G1ZZ" />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Phone</label>
                  <input value={addFormData.phone} onChange={(e) => setAddFormData({ ...addFormData, phone: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="+91 9876543210" />
                  {checkingDuplicate && (
                    <span className="text-[10px] text-muted-foreground">Checking existing numbers...</span>
                  )}
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Email</label>
                  <input type="email" value={addFormData.email} onChange={(e) => setAddFormData({ ...addFormData, email: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="client@company.com" />
                </div>
              </div>

              {addDuplicateMatches.length > 0 && (
                <div className="p-3 rounded-lg border border-amber-500/60 bg-amber-500/15 space-y-2">
                  <div className="flex items-start gap-2">
                    <AlertTriangle size={15} className="text-amber-400 shrink-0 mt-0.5" />
                    <div>
                      <p className="text-xs font-semibold text-amber-300">
                        Warning: This number is already assigned!
                      </p>
                      <p className="text-[11px] text-muted-foreground">
                        This number already exists with the Sales Executive below. You can send a callback reminder directly.
                      </p>
                    </div>
                  </div>
                  {addDuplicateMatches.map((m) => (
                    <div
                      key={`${m.entity_type || "lead"}-${m.id}`}
                      className="flex items-center justify-between gap-2 text-[11px] bg-background/60 px-2.5 py-2 rounded border border-amber-500/30"
                    >
                      <div className="min-w-0">
                        <p className="font-semibold text-foreground truncate">
                          {m.assigned_to_name || "Unassigned"}
                          {m.assigned_to_email ? ` (${m.assigned_to_email})` : ""}
                        </p>
                        <p className="text-[10px] text-muted-foreground truncate">
                          {m.entity_type === "account" ? "Customer" : "Lead"}: {m.company || m.full_name} • Status: {m.status || "PROSPECT"}
                        </p>
                      </div>
                      {m.assigned_to_id && isAdminOrManager && (
                        <button
                          type="button"
                          onClick={() =>
                            handleSendCallbackReminder(
                              m.id,
                              m.entity_type || "lead",
                              undefined,
                              m.assigned_to_name
                            )
                          }
                          disabled={sendingReminderId === m.id}
                          className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1 rounded bg-amber-500 hover:bg-amber-400 text-black text-[10px] font-semibold transition-colors disabled:opacity-50 cursor-pointer"
                        >
                          <Send size={10} />
                          {sendingReminderId === m.id ? "Sending..." : "Send Callback Reminder"}
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}

              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Location (City)</label>
                  <input value={addFormData.billing_city} onChange={(e) => setAddFormData({ ...addFormData, billing_city: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="Vadodara" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Location (State)</label>
                  <input value={addFormData.billing_state} onChange={(e) => setAddFormData({ ...addFormData, billing_state: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="Gujarat" />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Source</label>
                  <select value={addFormData.source} onChange={(e) => setAddFormData({ ...addFormData, source: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground capitalize">
                    {["exhibition", "website", "cold_call", "referral", "other"].map((s) => (
                      <option key={s} value={s}>{s.replace("_", " ")}</option>
                    ))}
                  </select>
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Customer Assignee (Assigned To)</label>
                  <select value={addFormData.owner_id} onChange={(e) => setAddFormData({ ...addFormData, owner_id: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground">
                    <option value="">Select Assignee</option>
                    {users.map((u) => (
                      <option key={u.id} value={u.id}>{u.first_name} {u.last_name || ""}</option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="flex flex-col gap-1.5">
                <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Product of Interest</label>
                <select value={addFormData.product_of_interest} onChange={(e) => setAddFormData({ ...addFormData, product_of_interest: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground">
                  <option value="">Select Product Model</option>
                  {products.map((p) => (
                    <option key={p.id} value={p.name}>{p.name}</option>
                  ))}
                </select>
              </div>

              <div className="flex justify-end gap-2 mt-4 pt-4 border-t border-border shrink-0">
                <button type="button" onClick={() => setIsAddModalOpen(false)} className="px-4 py-2 text-xs font-medium text-foreground hover:bg-secondary rounded transition-colors">Cancel</button>
                <button type="submit" className="px-4 py-2 text-xs font-medium bg-primary text-white rounded hover:bg-primary/90 transition-colors">Create Customer</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Edit Customer Modal */}
      {isEditModalOpen && editFormData && (
        <div className="fixed inset-0 bg-background/80 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="bg-card border border-border rounded-lg shadow-lg w-full max-w-lg overflow-hidden animate-in fade-in zoom-in-95 duration-200 max-h-[90vh] flex flex-col">
            <div className="flex items-center justify-between px-6 py-4 border-b border-border bg-muted/30">
              <h3 className="text-sm font-semibold text-foreground">Edit Customer</h3>
              <button onClick={() => { setIsEditModalOpen(false); setEditFormData(null); }} className="text-muted-foreground hover:text-foreground transition-colors">✕</button>
            </div>
            <form onSubmit={handleEditAccount} className="p-6 flex-1 overflow-y-auto flex flex-col gap-4">
              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Company Name</label>
                  <input required value={editFormData.name} onChange={(e) => setEditFormData({ ...editFormData, name: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="Keya Industries" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Customer Name (Contact Person)</label>
                  <input required value={editFormData.contact_name || ""} onChange={(e) => setEditFormData({ ...editFormData, contact_name: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="Rakesh Patel" />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Company Type</label>
                  <select value={editFormData.type || "prospect"} onChange={(e) => setEditFormData({ ...editFormData, type: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground capitalize">
                    {["prospect", "customer", "partner", "vendor"].map((t) => (
                      <option key={t} value={t}>{t}</option>
                    ))}
                  </select>
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">GST Number</label>
                  <input value={editFormData.gst_number || ""} onChange={(e) => setEditFormData({ ...editFormData, gst_number: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground font-mono" placeholder="24AAECK0154G1ZZ" />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Phone</label>
                  <input value={editFormData.phone || ""} onChange={(e) => setEditFormData({ ...editFormData, phone: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="+91 9876543210" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Email</label>
                  <input type="email" value={editFormData.email || ""} onChange={(e) => setEditFormData({ ...editFormData, email: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="client@company.com" />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Location (City)</label>
                  <input value={editFormData.billing_city || ""} onChange={(e) => setEditFormData({ ...editFormData, billing_city: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="Vadodara" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Location (State)</label>
                  <input value={editFormData.billing_state || ""} onChange={(e) => setEditFormData({ ...editFormData, billing_state: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground" placeholder="Gujarat" />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Source</label>
                  <select value={editFormData.source || "exhibition"} onChange={(e) => setEditFormData({ ...editFormData, source: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground capitalize">
                    {["exhibition", "website", "cold_call", "referral", "other"].map((s) => (
                      <option key={s} value={s}>{s.replace("_", " ")}</option>
                    ))}
                  </select>
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Customer Assignee (Assigned To)</label>
                  <select value={editFormData.owner_id || ""} onChange={(e) => setEditFormData({ ...editFormData, owner_id: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground">
                    <option value="">Select Assignee</option>
                    {users.map((u) => (
                      <option key={u.id} value={u.id}>{u.first_name} {u.last_name || ""}</option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="flex flex-col gap-1.5">
                <label className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">Product of Interest</label>
                <select value={editFormData.product_of_interest || ""} onChange={(e) => setEditFormData({ ...editFormData, product_of_interest: e.target.value })} className="px-3 py-2 bg-secondary/50 border border-border rounded text-xs focus:outline-none focus:border-primary text-foreground">
                  <option value="">Select Product Model</option>
                  {products.map((p) => (
                    <option key={p.id} value={p.name}>{p.name}</option>
                  ))}
                </select>
              </div>

              <div className="flex justify-end gap-2 mt-4 pt-4 border-t border-border shrink-0">
                <button type="button" onClick={() => { setIsEditModalOpen(false); setEditFormData(null); }} className="px-4 py-2 text-xs font-medium text-foreground hover:bg-secondary rounded transition-colors">Cancel</button>
                <button type="submit" className="px-4 py-2 text-xs font-medium bg-primary text-white rounded hover:bg-primary/90 transition-colors">Save Changes</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
