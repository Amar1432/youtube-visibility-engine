"use client";

import React, { useId, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
  Wand2,
} from "lucide-react";
import {
  apiFetch,
  CustomToneItem,
  PromptAutoFixResponse,
  PromptReviewResponse,
} from "@/lib/api";
import { Badge, Button, Input, Label, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast-provider";
import { cn } from "@/lib/utils";

const TONE_NAME_PATTERN = /^[a-z0-9][a-z0-9 _-]{0,31}$/;

export function normalizeToneLabel(raw: string): string {
  return raw.trim().replace(/\s+/g, " ").toLowerCase();
}

export function validateCustomTonesList(
  tones: CustomToneItem[] | null,
): string | null {
  if (tones === null) return null;
  if (tones.length === 0) {
    return "Add at least one custom tone or click Reset to inherit defaults.";
  }
  if (tones.length > 10) {
    return "You can save up to 10 custom tones.";
  }
  const seen = new Set<string>();
  for (const tone of tones) {
    const normalized = normalizeToneLabel(tone.name);
    if (!TONE_NAME_PATTERN.test(normalized)) {
      return `Tone "${tone.name || "(blank)"}" must be 1–32 characters using letters, numbers, spaces, hyphens, or underscores.`;
    }
    if (seen.has(normalized)) {
      return `Duplicate tone "${normalized}". Each tone name must be unique.`;
    }
    seen.add(normalized);
  }
  return null;
}

export interface PromptToneEditorProps {
  mode: "channel" | "global";
  promptText: string;
  inheritPrompt: boolean;
  globalOrDefaultPrompt: string;
  customTones: CustomToneItem[] | null;
  inheritedTones: CustomToneItem[];
  disabled?: boolean;
  review: PromptReviewResponse | null;
  onPromptChange: (nextText: string, nextInherit: boolean) => void;
  onCustomTonesChange: (nextTones: CustomToneItem[] | null) => void;
  onReviewChange: (nextReview: PromptReviewResponse | null) => void;
  onTestClear?: () => void;
  markdownPreview?: React.ReactNode;
}

export function PromptToneEditor({
  mode,
  promptText,
  inheritPrompt,
  globalOrDefaultPrompt,
  customTones,
  inheritedTones,
  disabled = false,
  review,
  onPromptChange,
  onCustomTonesChange,
  onReviewChange,
  onTestClear,
  markdownPreview,
}: PromptToneEditorProps) {
  const uid = useId();
  const promptId = `${uid}-prompt`;
  const reviewId = `${uid}-review`;
  const toneNameId = `${uid}-new-tone-name`;
  const toneDescId = `${uid}-new-tone-desc`;
  const toneErrorId = `${uid}-tone-error`;

  const toast = useToast();
  const [newToneName, setNewToneName] = useState("");
  const [newToneDesc, setNewToneDesc] = useState("");
  const [toneInputError, setToneInputError] = useState<string | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [fixingId, setFixingId] = useState<string | null>(null);
  const [reviewRequestError, setReviewRequestError] = useState<string | null>(null);
  const [fixNotice, setFixNotice] = useState<string | null>(null);

  const isInheritingTones = customTones === null;
  const activeTones = isInheritingTones ? inheritedTones : customTones;
  const tonesListError = validateCustomTonesList(customTones);
  const autoFixableCount =
    review?.items.filter((item) => item.auto_fixable).length ?? 0;

  function handleStartCustomizingTones() {
    setToneInputError(null);
    onCustomTonesChange(inheritedTones.map((t) => ({ ...t })));
    onTestClear?.();
  }

  function handleResetTones() {
    setToneInputError(null);
    onCustomTonesChange(null);
    onReviewChange(null);
    onTestClear?.();
  }

  function handleAddTone() {
    const normalized = normalizeToneLabel(newToneName);
    if (!TONE_NAME_PATTERN.test(normalized)) {
      setToneInputError(
        "Tone name must be 1–32 characters using letters, numbers, spaces, hyphens, or underscores.",
      );
      return;
    }
    const baseList = isInheritingTones ? inheritedTones : customTones;
    if (baseList.length >= 10) {
      setToneInputError("You can save up to 10 custom tones.");
      return;
    }
    if (baseList.some((t) => normalizeToneLabel(t.name) === normalized)) {
      setToneInputError(`Tone "${normalized}" is already in the list.`);
      return;
    }
    const nextList = [
      ...baseList.map((t) => ({ ...t })),
      { name: normalized, description: newToneDesc.trim() },
    ];
    setToneInputError(null);
    setNewToneName("");
    setNewToneDesc("");
    onCustomTonesChange(nextList);
    onReviewChange(null);
    onTestClear?.();
  }

  function handleUpdateTone(
    index: number,
    field: "name" | "description",
    value: string,
  ) {
    if (!customTones) return;
    setToneInputError(null);
    const next = customTones.map((item, idx) =>
      idx === index ? { ...item, [field]: value } : item,
    );
    onCustomTonesChange(next);
    onReviewChange(null);
    onTestClear?.();
  }

  function handleRemoveTone(index: number) {
    if (!customTones) return;
    setToneInputError(null);
    const next = customTones.filter((_, idx) => idx !== index);
    onCustomTonesChange(next);
    onReviewChange(null);
    onTestClear?.();
  }

  function handleToneKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter" && !e.nativeEvent.isComposing) {
      e.preventDefault();
      handleAddTone();
    }
  }

  async function handleReviewPrompt() {
    setReviewBusy(true);
    setReviewRequestError(null);
    setFixNotice(null);
    const reviewed = promptText;
    const tonesPayload =
      customTones && !tonesListError
        ? customTones.map((t) => ({
            name: normalizeToneLabel(t.name),
            description: t.description.trim(),
          }))
        : null;
    try {
      const result = await toast.track(
        apiFetch<PromptReviewResponse>("/api/channels/review-prompt", {
          method: "POST",
          body: JSON.stringify({
            custom_generation_prompt: reviewed.trim() ? reviewed : null,
            custom_tones: tonesPayload,
          }),
        }),
        {
          pending: "Reviewing prompt...",
          success: (res) => res.summary,
          error: (err) =>
            err instanceof Error ? err.message : "Failed to review prompt",
        },
      );
      onReviewChange(result);
    } catch (err) {
      setReviewRequestError(
        err instanceof Error ? err.message : "Failed to review prompt",
      );
    } finally {
      setReviewBusy(false);
    }
  }

  async function handleAutoFix(issueId: string | null) {
    setFixingId(issueId ?? "__all__");
    setReviewRequestError(null);
    setFixNotice(null);
    const tonesPayload =
      customTones && !tonesListError
        ? customTones.map((t) => ({
            name: normalizeToneLabel(t.name),
            description: t.description.trim(),
          }))
        : null;
    try {
      const result = await toast.track(
        apiFetch<PromptAutoFixResponse>("/api/channels/autofix-prompt", {
          method: "POST",
          body: JSON.stringify({
            custom_generation_prompt: promptText,
            issue_id: issueId,
            custom_tones: tonesPayload,
          }),
        }),
        {
          pending: "Applying targeted auto-fix...",
          success: (res) =>
            res.applied_count > 0
              ? `Fixed ${res.applied_count} prompt ${res.applied_count === 1 ? "issue" : "issues"}.`
              : "No changes were needed.",
          error: (err) =>
            err instanceof Error ? err.message : "Failed to apply auto-fix",
        },
      );
      const nextInherit =
        mode === "channel"
          ? !result.fixed_prompt.trim()
          : !result.fixed_prompt.trim() ||
            result.fixed_prompt.trim() === globalOrDefaultPrompt.trim();
      onPromptChange(result.fixed_prompt, nextInherit);
      onReviewChange(result.review);
      onTestClear?.();
      if (result.applied_count > 0) {
        const names = result.applied_fixes.map((f) => f.title).join("; ");
        setFixNotice(
          `Applied targeted fix (${names}) without rewriting the rest of your prompt.`,
        );
      } else {
        setFixNotice("No changes were needed for that part.");
      }
    } catch (err) {
      setReviewRequestError(
        err instanceof Error ? err.message : "Failed to apply auto-fix",
      );
    } finally {
      setFixingId(null);
    }
  }

  const promptStatusText =
    mode === "channel"
      ? inheritPrompt
        ? "Inheriting global prompt from Settings"
        : "Channel override active"
      : inheritPrompt
        ? "(default)"
        : "(custom)";

  const canResetPrompt =
    mode === "channel" ? !inheritPrompt : !inheritPrompt;

  return (
    <div className="space-y-4">
      {/* Custom Tones Section */}
      <div className="space-y-2.5 rounded-md border border-border bg-surface p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="space-y-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-xs font-semibold text-foreground">
                Comment tones
              </p>
              <Badge
                tone={isInheritingTones ? "neutral" : "success"}
                className="rounded-full px-2"
              >
                {isInheritingTones
                  ? mode === "channel"
                    ? "Inheriting global"
                    : "Built-in defaults"
                  : `Custom (${activeTones.length})`}
              </Badge>
            </div>
            <p className="text-[11px] text-muted">
              Define the exact tones allowed when generating and validating comments.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {isInheritingTones ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={disabled}
                onClick={handleStartCustomizingTones}
              >
                <Sparkles className="h-3 w-3" aria-hidden="true" />
                Customize tones
              </Button>
            ) : (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={disabled}
                onClick={handleResetTones}
              >
                <RotateCcw className="h-3 w-3" aria-hidden="true" />
                {mode === "channel" ? "Reset to global" : "Reset to defaults"}
              </Button>
            )}
          </div>
        </div>

        {isInheritingTones ? (
          <div className="flex flex-wrap gap-1.5">
            {activeTones.map((tone) => (
              <span
                key={tone.name}
                className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface-muted px-2.5 py-0.5 text-[11px]"
              >
                <span className="font-medium capitalize text-foreground">
                  {tone.name}
                </span>
                {tone.description && (
                  <span className="text-muted">— {tone.description}</span>
                )}
              </span>
            ))}
          </div>
        ) : (
          <div className="space-y-2.5">
            {customTones.length > 0 && (
              <div className="space-y-1.5">
                {customTones.map((tone, idx) => (
                  <div
                    key={idx}
                    className="flex flex-col gap-1.5 rounded border border-border bg-surface-muted/40 p-2 sm:flex-row sm:items-center"
                  >
                    <Input
                      aria-label={`Tone ${idx + 1} name`}
                      value={tone.name}
                      maxLength={32}
                      disabled={disabled}
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      onChange={(e) =>
                        handleUpdateTone(idx, "name", e.target.value)
                      }
                      placeholder="Tone name (e.g. analytical)"
                      className="sm:w-44 font-mono text-xs"
                    />
                    <Input
                      aria-label={`Tone ${idx + 1} description`}
                      value={tone.description}
                      maxLength={300}
                      disabled={disabled}
                      onChange={(e) =>
                        handleUpdateTone(idx, "description", e.target.value)
                      }
                      placeholder="Guidance (e.g. concise breakdown of tradeoffs)"
                      className="flex-1 text-xs"
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      disabled={disabled}
                      aria-label={`Remove tone ${tone.name || idx + 1}`}
                      onClick={() => handleRemoveTone(idx)}
                      className="self-end text-red-600 hover:bg-red-500/10 hover:text-red-700 sm:self-center"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </Button>
                  </div>
                ))}
              </div>
            )}

            <div className="grid gap-1.5 rounded border border-dashed border-border p-2 sm:grid-cols-[11rem_1fr_auto] sm:items-end">
              <div>
                <Label htmlFor={toneNameId} className="mb-1 text-[11px] text-muted">
                  New tone name
                </Label>
                <Input
                  id={toneNameId}
                  value={newToneName}
                  maxLength={32}
                  disabled={disabled}
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  enterKeyHint="done"
                  onKeyDown={handleToneKeyDown}
                  onChange={(e) => {
                    setNewToneName(e.target.value);
                    setToneInputError(null);
                  }}
                  placeholder="e.g. analytical"
                  className="font-mono text-xs"
                />
              </div>
              <div>
                <Label htmlFor={toneDescId} className="mb-1 text-[11px] text-muted">
                  Style description (optional)
                </Label>
                <Input
                  id={toneDescId}
                  value={newToneDesc}
                  maxLength={300}
                  disabled={disabled}
                  enterKeyHint="done"
                  onKeyDown={handleToneKeyDown}
                  onChange={(e) => setNewToneDesc(e.target.value)}
                  placeholder="What should comments in this tone sound like?"
                  className="text-xs"
                />
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={disabled || !newToneName.trim()}
                onClick={handleAddTone}
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                Add tone
              </Button>
            </div>

            {(toneInputError || tonesListError) && (
              <p
                id={toneErrorId}
                role="alert"
                className="text-xs text-red-600 dark:text-red-400"
              >
                {toneInputError || tonesListError}
              </p>
            )}
          </div>
        )}
      </div>

      {/* Custom Prompt Section */}
      <div className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Label htmlFor={promptId} className="text-foreground">
            {mode === "channel"
              ? "Custom prompt for comments"
              : `Comment generation prompt ${promptStatusText}`}
          </Label>
          <div className="flex items-center gap-2 text-[11px]">
            {mode === "channel" && (
              <span className="text-muted">{promptStatusText}</span>
            )}
            {canResetPrompt && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={disabled}
                onClick={() => {
                  onPromptChange(globalOrDefaultPrompt, true);
                  onReviewChange(null);
                  setFixNotice(null);
                  setReviewRequestError(null);
                  onTestClear?.();
                }}
              >
                <RotateCcw className="h-3 w-3" aria-hidden="true" />
                {mode === "channel" ? "Reset to global" : "Reset to Default"}
              </Button>
            )}
          </div>
        </div>

        <Textarea
          id={promptId}
          aria-label="Custom prompt for comments"
          aria-invalid={review && !review.can_save ? "true" : "false"}
          aria-describedby={review ? reviewId : undefined}
          rows={10}
          disabled={disabled}
          value={promptText}
          onChange={(e) => {
            const val = e.target.value;
            const nextInherit =
              mode === "channel"
                ? !val.trim()
                : !val.trim() || val.trim() === globalOrDefaultPrompt.trim();
            onPromptChange(val, nextInherit);
            onReviewChange(null);
            setFixNotice(null);
            setReviewRequestError(null);
            onTestClear?.();
          }}
          className={cn(
            "font-mono text-xs",
            review && !review.can_save && "border-red-500/70",
          )}
          placeholder={
            mode === "channel"
              ? "Leave blank to inherit the global prompt from Settings, or write channel-specific instructions..."
              : "System prompt for comment generation..."
          }
        />

        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted">
          <span>
            Keep JSON output with &apos;context&apos; and &apos;comments&apos;. Selected
            language and saved tones are enforced automatically.
          </span>
          <span
            className={cn(
              "font-mono tabular-nums",
              promptText.length > 20000 && "font-semibold text-red-600 dark:text-red-400",
            )}
          >
            {promptText.length.toLocaleString()} / 20,000
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Button
            type="button"
            variant="outline"
            size="sm"
            loading={reviewBusy}
            disabled={disabled || fixingId !== null}
            onClick={handleReviewPrompt}
          >
            {reviewBusy ? "Reviewing..." : "Review prompt"}
          </Button>
          {autoFixableCount > 1 && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              loading={fixingId === "__all__"}
              disabled={disabled || fixingId !== null}
              onClick={() => handleAutoFix(null)}
            >
              {fixingId !== "__all__" && <Wand2 className="h-3.5 w-3.5" aria-hidden="true" />}
              {fixingId === "__all__"
                ? "Fixing..."
                : `Auto-fix all (${autoFixableCount})`}
            </Button>
          )}
        </div>

        {reviewRequestError && (
          <p role="alert" className="text-xs text-red-600 dark:text-red-400">
            {reviewRequestError}
          </p>
        )}

        {fixNotice && (
          <p
            role="status"
            aria-live="polite"
            className="flex items-center gap-1.5 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1.5 text-xs text-emerald-700 dark:text-emerald-300"
          >
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{fixNotice}</span>
          </p>
        )}

        {review && (
          <div
            id={reviewId}
            role={review.can_save ? "status" : "alert"}
            aria-live="polite"
            className={cn(
              "space-y-2.5 rounded-md border p-3 text-xs",
              !review.can_save
                ? "border-red-500/40 bg-red-500/5"
                : review.items.length > 0
                  ? "border-amber-500/40 bg-amber-500/5"
                  : "border-emerald-500/30 bg-emerald-500/5",
            )}
          >
            <div className="flex items-start gap-2 font-medium">
              {!review.can_save ? (
                <AlertCircle
                  className="mt-0.5 h-4 w-4 shrink-0 text-red-600 dark:text-red-400"
                  aria-hidden="true"
                />
              ) : review.items.length > 0 ? (
                <AlertTriangle
                  className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400"
                  aria-hidden="true"
                />
              ) : (
                <CheckCircle2
                  className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400"
                  aria-hidden="true"
                />
              )}
              <span>{review.summary}</span>
            </div>

            {review.items.length > 0 && (
              <ul className="space-y-2.5">
                {review.items.map((item) => {
                  const isBlocking = item.severity === "error";
                  return (
                    <li
                      key={item.id}
                      className="space-y-2 rounded-md border border-border bg-surface p-2.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge tone={isBlocking ? "danger" : "warning"}>
                            {isBlocking ? "Blocking error" : "Suggestion"}
                          </Badge>
                          <span className="font-semibold text-foreground">
                            {item.title}
                          </span>
                        </div>
                        {item.auto_fixable && (
                          <Button
                            type="button"
                            variant={isBlocking ? "primary" : "outline"}
                            size="sm"
                            loading={fixingId === item.id}
                            disabled={disabled || fixingId !== null}
                            onClick={() => handleAutoFix(item.id)}
                          >
                            {fixingId !== item.id && <Wand2 className="h-3 w-3" aria-hidden="true" />}
                            {fixingId === item.id
                              ? "Fixing..."
                              : item.fix_label || "Auto-fix"}
                          </Button>
                        )}
                      </div>

                      <p className="text-foreground/90">{item.message}</p>

                      {item.matched_text && (
                        <div className="space-y-1">
                          <p className="text-[11px] font-medium text-muted">
                            Failing part in your prompt:
                          </p>
                          <pre className="overflow-x-auto whitespace-pre-wrap rounded border border-border bg-surface-muted px-2 py-1 font-mono text-[11px] text-foreground">
                            {item.matched_text}
                          </pre>
                        </div>
                      )}

                      {item.suggestions.length > 0 && (
                        <div className="space-y-1">
                          <p className="text-[11px] font-medium text-muted">
                            Ways to fix:
                          </p>
                          <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-muted">
                            {item.suggestions.map((suggestion) => (
                              <li key={suggestion}>{suggestion}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        )}

        {markdownPreview}
      </div>
    </div>
  );
}
