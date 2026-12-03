import { useEffect, useState, useCallback, useRef } from "react";
import { useNavigate } from "react-router";
import { Phone, CheckCircle2, X, BellRing, ArrowRight } from "lucide-react";
import { leadsAPI } from "../../lib/api";
import { getToken } from "../../lib/auth";

interface AssignedLead {
  id: string;
  first_name?: string;
  last_name?: string;
  company?: string;
  phone?: string;
  mobile?: string;
  remarks?: string;
  assigned_at?: string;
  created_at?: string;
}

interface NewAssignedPopupProps {
  onCountChange?: (count: number) => void;
}

export function NewAssignedPopup({ onCountChange }: NewAssignedPopupProps) {
  const navigate = useNavigate();
  const [items, setItems] = useState<AssignedLead[]>([]);
  const [isOpen, setIsOpen] = useState(false);
  const [checkingId, setCheckingId] = useState<string | null>(null);
  const seenIdsRef = useRef<Set<string>>(new Set());

  const fetchNewAssigned = useCallback(async () => {
    if (!getToken()) return;
    try {
      const res = await leadsAPI.newAssigned();
      const list: AssignedLead[] = Array.isArray(res.data) ? res.data : [];
      setItems(list);
      onCountChange?.(list.length);

      const hasUnseen = list.some((item) => !seenIdsRef.current.has(item.id));
      if (list.length > 0 && hasUnseen) {
        list.forEach((item) => seenIdsRef.current.add(item.id));
        setIsOpen(true);
      } else if (list.length === 0) {
        setIsOpen(false);
      }
    } catch (err) {
      // Silently ignore transient polling errors
      console.error("Failed to poll new assigned leads:", err);
    }
  }, [onCountChange]);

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

    return () => {
      clearInterval(interval);
      window.removeEventListener("leads-assignment-updated", handleRefresh);
    };
  }, [fetchNewAssigned]);

  const handleCheck = async (id: string) => {
    try {
      setCheckingId(id);
      await leadsAPI.checkAssignment(id);
      const remaining = items.filter((item) => item.id !== id);
      setItems(remaining);
      onCountChange?.(remaining.length);
      if (remaining.length === 0) {
        setIsOpen(false);
      }
      window.dispatchEvent(new CustomEvent("leads-assignment-updated"));
    } catch (err: any) {
      console.error("Failed to check assignment:", err);
      alert(err.response?.data?.detail || "Failed to mark assignment as checked.");
    } finally {
      setCheckingId(null);
    }
  };

  const handleViewInLeads = () => {
    setIsOpen(false);
    navigate("/leads?tab=new_assigned");
  };

  if (!isOpen || items.length === 0) return null;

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
                New Assigned Number
                <span className="px-1.5 py-0.5 text-[10px] font-mono font-bold rounded-full bg-yellow-500 text-black">
                  {items.length}
                </span>
              </h3>
              <p className="text-[11px] text-muted-foreground">
                Admin assigned new mobile number(s) to you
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
            const displayNumber = item.mobile || item.phone || "No number";
            const displayName = `${item.first_name || ""} ${item.last_name || ""}`.trim();
            return (
              <div
                key={item.id}
                className="p-3 rounded-lg bg-yellow-500/10 border border-yellow-500/40 flex items-start justify-between gap-3"
              >
                <div className="min-w-0 flex-1">
                  <a
                    href={`tel:${displayNumber}`}
                    className="inline-flex items-center gap-1.5 text-sm font-mono font-bold text-yellow-400 hover:underline"
                  >
                    <Phone size={13} />
                    {displayNumber}
                  </a>
                  {displayName && displayName !== `Mobile Lead ${displayNumber}` && (
                    <p className="text-xs font-medium text-foreground mt-0.5 truncate">
                      {displayName}
                      {item.company ? ` • ${item.company}` : ""}
                    </p>
                  )}
                  {item.remarks && (
                    <p className="text-[11px] text-muted-foreground mt-1 line-clamp-2">
                      {item.remarks}
                    </p>
                  )}
                  <p className="text-[10px] font-mono text-muted-foreground/70 mt-1">
                    Assigned: {new Date(item.assigned_at || item.created_at || Date.now()).toLocaleString()}
                  </p>
                </div>

                <button
                  onClick={() => handleCheck(item.id)}
                  disabled={checkingId === item.id}
                  className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1.5 rounded bg-yellow-500 hover:bg-yellow-400 text-black text-[11px] font-semibold transition-colors disabled:opacity-50 cursor-pointer"
                >
                  <CheckCircle2 size={13} />
                  {checkingId === item.id ? "Checking..." : "Check"}
                </button>
              </div>
            );
          })}
        </div>

        <div className="flex items-center justify-between px-5 py-3 border-t border-border bg-muted/20">
          <button
            onClick={() => setIsOpen(false)}
            className="px-3 py-1.5 text-xs font-medium text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
          >
            Remind Later
          </button>
          <button
            onClick={handleViewInLeads}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded bg-primary text-white text-xs font-medium hover:bg-primary/90 transition-colors cursor-pointer"
          >
            <span>Open New Assigned</span>
            <ArrowRight size={13} />
          </button>
        </div>
      </div>
    </div>
  );
}
