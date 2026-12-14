"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { AlertCircle, CheckCircle2, Info, Loader2, X } from "lucide-react";
import { cn } from "@/lib/utils";

export type ToastKind = "loading" | "success" | "error" | "info";

export interface ToastItem {
  id: string;
  kind: ToastKind;
  title?: string;
  message: string;
  durationMs: number | null;
}

export interface TrackOptions<T> {
  pending: string;
  success: string | ((result: T) => string);
  error?: string | ((err: unknown) => string);
  delayMs?: number;
}

export interface ToastApi {
  success: (message: string, title?: string) => string;
  error: (message: string, title?: string) => string;
  info: (message: string, title?: string) => string;
  loading: (message: string, title?: string) => string;
  update: (id: string, patch: Partial<Omit<ToastItem, "id">>) => void;
  dismiss: (id: string) => void;
  track: <T>(operation: Promise<T> | (() => Promise<T>), options: TrackOptions<T>) => Promise<T>;
}

const ToastContext = createContext<ToastApi | null>(null);

function announceText(text: string, setAnnouncement: (msg: string) => void) {
  if (typeof document === "undefined") return;
  if (document.querySelector("dialog[open]")) return;
  const docWithNotify = document as Document & {
    ariaNotify?: (text: string, opts?: { priority?: "normal" | "high" }) => void;
  };
  if (typeof docWithNotify.ariaNotify === "function") {
    docWithNotify.ariaNotify(text);
    return;
  }
  setAnnouncement("");
  window.setTimeout(() => setAnnouncement(text), 20);
}

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [announcement, setAnnouncement] = useState("");
  const timersRef = useRef<Map<string, number>>(new Map());
  const pausedIdsRef = useRef<Set<string>>(new Set());
  const closeRefs = useRef<Map<string, HTMLButtonElement | null>>(new Map());
  const counterRef = useRef(0);

  const clearTimer = useCallback((id: string) => {
    const existing = timersRef.current.get(id);
    if (existing !== undefined) {
      window.clearTimeout(existing);
      timersRef.current.delete(id);
    }
  }, []);

  const dismiss = useCallback(
    (id: string) => {
      clearTimer(id);
      pausedIdsRef.current.delete(id);
      setToasts((prev) => prev.filter((t) => t.id !== id));
    },
    [clearTimer],
  );

  const scheduleDismiss = useCallback(
    (id: string, durationMs: number | null) => {
      clearTimer(id);
      if (durationMs === null || pausedIdsRef.current.has(id)) return;
      const handle = window.setTimeout(() => {
        dismiss(id);
      }, durationMs);
      timersRef.current.set(id, handle);
    },
    [clearTimer, dismiss],
  );

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      timers.forEach((handle) => window.clearTimeout(handle));
      timers.clear();
    };
  }, []);

  const addToast = useCallback(
    (kind: ToastKind, message: string, title?: string, durationOverride?: number | null) => {
      const id = `toast-${++counterRef.current}`;
      const durationMs =
        durationOverride !== undefined
          ? durationOverride
          : kind === "loading"
            ? null
            : kind === "error"
              ? 8000
              : 4500;
      const item: ToastItem = { id, kind, title, message, durationMs };
      setToasts((prev) => [...prev.slice(-4), item]);
      if (kind !== "loading") {
        announceText(title ? `${title}: ${message}` : message, setAnnouncement);
      }
      scheduleDismiss(id, durationMs);
      return id;
    },
    [scheduleDismiss],
  );

  const update = useCallback(
    (id: string, patch: Partial<Omit<ToastItem, "id">>) => {
      let nextDuration: number | null | undefined = patch.durationMs;
      setToasts((prev) =>
        prev.map((item) => {
          if (item.id !== id) return item;
          const nextKind = patch.kind ?? item.kind;
          if (nextDuration === undefined) {
            nextDuration =
              nextKind === "loading" ? null : nextKind === "error" ? 8000 : 4500;
          }
          const updated: ToastItem = {
            ...item,
            ...patch,
            kind: nextKind,
            durationMs: nextDuration,
          };
          if (nextKind !== "loading") {
            announceText(
              updated.title ? `${updated.title}: ${updated.message}` : updated.message,
              setAnnouncement,
            );
          }
          return updated;
        }),
      );
      if (nextDuration !== undefined) {
        scheduleDismiss(id, nextDuration);
      }
    },
    [scheduleDismiss],
  );

  const success = useCallback(
    (message: string, title?: string) => addToast("success", message, title),
    [addToast],
  );
  const error = useCallback(
    (message: string, title?: string) => addToast("error", message, title),
    [addToast],
  );
  const info = useCallback(
    (message: string, title?: string) => addToast("info", message, title),
    [addToast],
  );
  const loading = useCallback(
    (message: string, title?: string) => addToast("loading", message, title),
    [addToast],
  );

  const track = useCallback(
    async <T,>(
      operation: Promise<T> | (() => Promise<T>),
      options: TrackOptions<T>,
    ): Promise<T> => {
      const delayMs = options.delayMs ?? 450;
      let activeId: string | null = null;
      const delayTimer = window.setTimeout(() => {
        activeId = addToast("loading", options.pending);
      }, delayMs);

      try {
        const promise = typeof operation === "function" ? operation() : operation;
        const result = await promise;
        window.clearTimeout(delayTimer);
        const msg =
          typeof options.success === "function"
            ? options.success(result)
            : options.success;
        if (activeId) {
          update(activeId, { kind: "success", message: msg });
        } else {
          addToast("success", msg);
        }
        return result;
      } catch (err) {
        window.clearTimeout(delayTimer);
        const msg = options.error
          ? typeof options.error === "function"
            ? options.error(err)
            : options.error
          : err instanceof Error
            ? err.message
            : "Operation failed";
        if (activeId) {
          update(activeId, { kind: "error", message: msg });
        } else {
          addToast("error", msg);
        }
        throw err;
      }
    },
    [addToast, update],
  );

  const api = useMemo<ToastApi>(
    () => ({ success, error, info, loading, update, dismiss, track }),
    [success, error, info, loading, update, dismiss, track],
  );

  function handleDismissClick(id: string, index: number) {
    const remaining = toasts.filter((t) => t.id !== id);
    const nextFocusTarget = remaining[index] ?? remaining[index - 1];
    dismiss(id);
    if (nextFocusTarget) {
      window.setTimeout(() => {
        closeRefs.current.get(nextFocusTarget.id)?.focus();
      }, 0);
    }
  }

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div aria-live="polite" aria-atomic="true" className="sr-only">
        {announcement}
      </div>
      <div
        role="region"
        aria-label="Notifications"
        className="pointer-events-none fixed inset-x-4 bottom-4 z-50 flex flex-col items-end gap-2 sm:inset-x-auto sm:right-4 sm:w-full sm:max-w-sm"
      >
        {toasts.map((item, idx) => (
          <div
            key={item.id}
            onMouseEnter={() => {
              pausedIdsRef.current.add(item.id);
              clearTimer(item.id);
            }}
            onMouseLeave={() => {
              pausedIdsRef.current.delete(item.id);
              scheduleDismiss(item.id, item.durationMs);
            }}
            onFocus={() => {
              pausedIdsRef.current.add(item.id);
              clearTimer(item.id);
            }}
            onBlur={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                pausedIdsRef.current.delete(item.id);
                scheduleDismiss(item.id, item.durationMs);
              }
            }}
            className={cn(
              "pointer-events-auto flex w-full items-start gap-2.5 rounded-lg border bg-surface p-3 text-xs text-foreground shadow-lg transition-all motion-reduce:transition-none",
              item.kind === "error" && "border-red-500/45 bg-surface",
              item.kind === "success" && "border-emerald-500/45 bg-surface",
              item.kind === "loading" && "border-border bg-surface",
              item.kind === "info" && "border-border bg-surface",
            )}
          >
            <span className="mt-0.5 shrink-0" aria-hidden="true">
              {item.kind === "loading" && (
                <Loader2 className="h-4 w-4 animate-spin text-primary motion-reduce:animate-none" />
              )}
              {item.kind === "success" && (
                <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
              )}
              {item.kind === "error" && (
                <AlertCircle className="h-4 w-4 text-red-600 dark:text-red-400" />
              )}
              {item.kind === "info" && <Info className="h-4 w-4 text-primary" />}
            </span>
            <div className="min-w-0 flex-1 space-y-0.5">
              {item.title && <p className="font-semibold text-foreground">{item.title}</p>}
              <p className="break-words leading-snug text-foreground/90">{item.message}</p>
            </div>
            <button
              ref={(el) => {
                if (el) closeRefs.current.set(item.id, el);
                else closeRefs.current.delete(item.id);
              }}
              type="button"
              aria-label="Dismiss notification"
              onClick={() => handleDismissClick(item.id, idx)}
              className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded text-muted transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

const NOOP_TOAST: ToastApi = {
  success: () => "",
  error: () => "",
  info: () => "",
  loading: () => "",
  update: () => {},
  dismiss: () => {},
  track: async (operation) => (typeof operation === "function" ? operation() : operation),
};

export function useToast(): ToastApi {
  return useContext(ToastContext) ?? NOOP_TOAST;
}
