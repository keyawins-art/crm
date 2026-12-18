import { useEffect, useState, useCallback, useRef } from "react";
import { useNavigate } from "react-router";
import { Phone, CheckCircle2, X, BellRing, ArrowRight } from "lucide-react";
import { accountsAPI, leadsAPI } from "../../lib/api";
import { getToken } from "../../lib/auth";

interface AssignedItem {
  id: string;
  entity_type: "lead" | "account";
  display_name: string;
  company?: string;
  phone?: string;
  remarks?: string;
  is_callback_reminder?: boolean;
  reminder_note?: string;
  assigned_at?: string;
  created_at?: string;
}

interface NewAssignedCounts {
  leads: number;
  accounts: number;
  total: number;
}

interface NewAssignedPopupProps {
  onCountChange?: (counts: NewAssignedCounts) => void;
}

export function NewAssignedPopup({ onCountChange }: NewAssignedPopupProps) {
  const navigate = useNavigate();
  const [items, setItems] = useState<AssignedItem[]>([]);
  const [isOpen, setIsOpen] = useState(false);
  const [checkingId, setCheckingId] = useState<string | null>(null);
  const seenIdsRef = useRef<Set<string>>(new Set());

  const publishCounts = useCallback(
    (list: AssignedItem[]) => {
      const leads = list.filter((i) => i.entity_type === "lead").length;
      const accounts = list.filter((i) => i.entity_type === "account").length;
      onCountChange?.({ leads, accounts, total: list.length });
    },
    [onCountChange]
  );

  const fetchNewAssigned = useCallback(async () => {
    if (!getToken()) return;
    try {
      const [leadRes, accRes] = await Promise.allSettled([
        leadsAPI.newAssigned(),
        accountsAPI.newAssigned(),
      ]);

      const leadList: AssignedItem[] =
        leadRes.status === "fulfilled" && Array.isArray(leadRes.value.data)
          ? leadRes.value.data.map((l: any) => ({
              id: l.id,
              entity_type: "lead" as const,
              display_name: `${l.first_name || ""} ${l.last_name || ""}`.trim(),
              company: l.company,
              phone: l.mobile || l.phone,
              remarks: l.remarks,
              is_callback_reminder: l.is_callback_reminder,
              reminder_note: l.reminder_note,
              assigned_at: l.assigned_at,
              created_at: l.created_at,
            }))
          : [];

      const accList: AssignedItem[] =
        accRes.status === "fulfilled" && Array.isArray(accRes.value.data)
          ? accRes.value.data.map((a: any) => ({
              id: a.id,
              entity_type: "account" as const,
              display_name: a.contact_name || a.name,
              company: a.name,
              phone: a.phone,
              remarks: a.product_of_interest || a.description,
              is_callback_reminder: a.is_callback_reminder,
              reminder_note: a.reminder_note,
              assigned_at: a.assigned_at,
              created_at: a.created_at,
            }))
          : [];

      const combined = [...accList, ...leadList].sort(
        (a, b) =>
          new Date(b.assigned_at || b.created_at || 0).getTime() -
          new Date(a.assigned_at || a.created_at || 0).getTime()
      );

      setItems(combined);
      publishCounts(combined);

      const getSeenKey = (item: AssignedItem) =>
        `${item.entity_type}:${item.id}:${item.assigned_at || ""}`;
      const hasUnseen = combined.some((item) => !seenIdsRef.current.has(getSeenKey(item)));
      if (combined.length > 0 && hasUnseen) {
        combined.forEach((item) => seenIdsRef.current.add(getSeenKey(item)));
        setIsOpen(true);
      } else if (combined.length === 0) {
        setIsOpen(false);
      }
    } catch (err) {
      console.error("Failed to poll new assigned items:", err);
    }
  }, [publishCounts]);

  useEffect(() => {
    fetchNewAssigned();
    const interval = setInterval(() => {
      if (document.visibilityState === "visible") {
        fetchNewAssigned();
      }
    }, 8000);

    const handleRefresh = () => {
      fetchNewAssigned();
    };
    window.addEventListener("leads-assignment-updated", handleRefresh);
    window.addEventListener("customers-assignment-updated", handleRefresh);

    return () => {
      clearInterval(interval);
      window.removeEventListener("leads-assignment-updated", handleRefresh);
      window.removeEventListener("customers-assignment-updated", handleRefresh);
    };
  }, [fetchNewAssigned]);

  const handleCheck = async (item: AssignedItem) => {
    try {
      setCheckingId(`${item.entity_type}:${item.id}`);
      if (item.entity_type === "account") {
        await accountsAPI.checkAssignment(item.id);
      } else {
        await leadsAPI.checkAssignment(item.id);
      }
      const remaining = items.filter(
        (entry) => !(entry.id === item.id && entry.entity_type === item.entity_type)
      );
      setItems(remaining);
      publishCounts(remaining);
      window.dispatchEvent(new CustomEvent("leads-assignment-updated"));
      window.dispatchEvent(new CustomEvent("customers-assignment-updated"));
      if (remaining.length === 0) {
        setIsOpen(false);
        if (item.is_callback_reminder) {
          navigate(
            item.entity_type === "account"
              ? "/accounts?tab=callback_reminder"
              : "/leads?tab=callback_reminder"
          );
        }
      }
    } catch (err: any) {
      console.error("Failed to check assignment:", err);
      alert(err.response?.data?.detail || "Failed to mark assignment as checked.");
    } finally {
      setCheckingId(null);
    }
  };

  if (!isOpen || items.length === 0) return null;

  const hasAccounts = items.some((i) => i.entity_type === "account");
  const hasLeads = items.some((i) => i.entity_type === "lead");

  return (
    <div className="fixed inset-0 bg-background/70 backdrop-blur-xs z-50 flex items-center justify-center p-4">
      <div className="bg-card border-2 border-yellow-500/60 rounded-xl shadow-2xl w-full max-w-md overflow-hidden animate-in fade-in zoom-in-95 duration-200">
        <div className="flex items-center justify-between px-5 py-3.5 bg-yellow-500/15 border-b border-yellow-500/30">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-full bg-yellow-500/20 flex items-center justify-center text-yellow-400">
              <BellRing size={16} />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-foreground flex items-center gap-2">
                {items.some((i) => i.is_callback_reminder)
                  ? "New Assigned & Callback Alert"
                  : "New Assigned Record(s)"}
                <span className="px-1.5 py-0.5 text-[10px] font-mono font-bold rounded-full bg-yellow-500 text-black">
                  {items.length}
                </span>
              </h3>
              <p className="text-[11px] text-muted-foreground">
                {items.some((i) => i.is_callback_reminder)
                  ? "Admin sent new assignment / callback reminder(s)"
                  : "Admin assigned new Lead / Customer record(s) to you"}
              </p>
            </div>
          </div>
          <button
            onClick={() => setIsOpen(false)}
            className="text-muted-foreground hover:text-foreground transition-colors p-1 cursor-pointer"
            title="Dismiss popup"
          >
            <X size={16} />
          </button>
        </div>

        <div className="p-4 max-h-[55vh] overflow-y-auto space-y-2.5">
          {items.map((item) => {
            const displayNumber = item.phone || "No number";
            const itemKey = `${item.entity_type}:${item.id}`;
            return (
              <div
                key={itemKey}
                className="p-3 rounded-lg bg-yellow-500/10 border border-yellow-500/40 flex items-start justify-between gap-3"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span
                      className={`px-1.5 py-0.5 rounded text-[9px] font-bold uppercase tracking-wide ${
                        item.entity_type === "account"
                          ? "bg-primary/25 text-primary border border-primary/40"
                          : "bg-secondary text-foreground border border-border"
                      }`}
                    >
                      {item.entity_type === "account" ? "Customer" : "Lead"}
                    </span>
                    <a
                      href={`tel:${displayNumber}`}
                      className="inline-flex items-center gap-1.5 text-sm font-mono font-bold text-yellow-400 hover:underline"
                    >
                      <Phone size={13} />
                      {displayNumber}
                    </a>
                    {item.is_callback_reminder && (
                      <span className="px-1.5 py-0.5 rounded bg-orange-500 text-white text-[9px] font-bold uppercase tracking-wide">
                        Callback Reminder
                      </span>
                    )}
                  </div>
                  {item.display_name && item.display_name !== `Mobile Lead ${displayNumber}` && (
                    <p className="text-xs font-medium text-foreground mt-0.5 truncate">
                      {item.display_name}
                      {item.company && item.company !== item.display_name ? ` • ${item.company}` : ""}
                    </p>
                  )}
                  {item.is_callback_reminder && item.reminder_note && (
                    <p className="text-[11px] font-medium text-orange-300 mt-1">
                      Reminder: {item.reminder_note}
                    </p>
                  )}
                  {item.remarks && (
                    <p className="text-[11px] text-muted-foreground mt-1 line-clamp-2">
                      {item.remarks}
                    </p>
                  )}
                  <p className="text-[10px] font-mono text-muted-foreground/70 mt-1">
                    {item.is_callback_reminder ? "Reminder sent" : "Assigned"}:{" "}
                    {new Date(item.assigned_at || item.created_at || Date.now()).toLocaleString()}
                  </p>
                </div>

                <button
                  onClick={() => handleCheck(item)}
                  disabled={checkingId === itemKey}
                  className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1.5 rounded bg-yellow-500 hover:bg-yellow-400 text-black text-[11px] font-semibold transition-colors disabled:opacity-50 cursor-pointer"
                >
                  <CheckCircle2 size={13} />
                  {checkingId === itemKey ? "Checking..." : "Check"}
                </button>
              </div>
            );
          })}
        </div>

        <div className="flex items-center justify-between gap-2 px-5 py-3 border-t border-border bg-muted/20">
          <button
            onClick={() => setIsOpen(false)}
            className="px-3 py-1.5 text-xs font-medium text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
          >
            Remind Later
          </button>
          <div className="flex items-center gap-2">
            {hasAccounts && (
              <button
                onClick={() => {
                  const onlyCallbacks = items
                    .filter((i) => i.entity_type === "account")
                    .every((i) => i.is_callback_reminder);
                  setIsOpen(false);
                  navigate(`/accounts?tab=${onlyCallbacks ? "callback_reminder" : "new_assigned"}`);
                }}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-primary text-white text-xs font-medium hover:bg-primary/90 transition-colors cursor-pointer"
              >
                <span>Open Customers</span>
                <ArrowRight size={13} />
              </button>
            )}
            {hasLeads && (
              <button
                onClick={() => {
                  const onlyCallbacks = items
                    .filter((i) => i.entity_type === "lead")
                    .every((i) => i.is_callback_reminder);
                  setIsOpen(false);
                  navigate(`/leads?tab=${onlyCallbacks ? "callback_reminder" : "new_assigned"}`);
                }}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-yellow-500 text-black text-xs font-semibold hover:bg-yellow-400 transition-colors cursor-pointer"
              >
                <span>Open Leads</span>
                <ArrowRight size={13} />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
