import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import Navbar from "@/components/apx/navbar";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Tabs,
  TabsList,
  TabsTrigger,
  TabsContent,
} from "@/components/ui/tabs";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  useListStyleGuidelines,
  useCreateStyleGuideline,
  useUpdateStyleGuideline,
  listStyleGuidelinesKey,
  useGetSettings,
  useUpdateSettings,
  useListImageModels,
  useListEvalCriteria,
  useUpdateEvalCriterion,
  useResetEvalCriterion,
  listEvalCriteriaKey,
  type StyleGuidelineOut,
  type SettingsOut,
  type SettingsUpdate,
  type EvalCriterionOut,
} from "@/lib/api";
import { CHECKERBOARD_STYLE, IMAGE_MODEL_STORAGE_KEY } from "@/lib/image-models";
import { ScopeChip } from "@/components/brand-kit-select";
import { Save, Sparkles, Plus, Trash2, Pencil, ClipboardCheck } from "lucide-react";
import { toast } from "sonner";

export const Route = createFileRoute("/settings")({
  component: SettingsPage,
});

function SettingsPage() {
  return (
    <div className="min-h-screen bg-background flex flex-col">
      <Navbar />
      <main className="flex-1 px-4 sm:px-6 py-6 max-w-4xl w-full mx-auto">
        <h1 className="text-2xl font-semibold mb-1">Settings</h1>
        <p className="text-sm text-muted-foreground mb-6">
          Brand kits shape Compose creatives and set the rules the judges check. Eval Criteria are
          the scores every image gets. Model Settings set the defaults for generation.
        </p>
        <Tabs defaultValue="guidelines" className="w-full">
          <TabsList>
            <TabsTrigger value="guidelines">Brand Kits</TabsTrigger>
            <TabsTrigger value="eval">Eval Criteria</TabsTrigger>
            <TabsTrigger value="models">Model Settings</TabsTrigger>
          </TabsList>
          <TabsContent value="guidelines" className="pt-4">
            <StyleGuidelinesTab />
          </TabsContent>
          <TabsContent value="eval" className="pt-4">
            <EvalCriteriaTab />
          </TabsContent>
          <TabsContent value="models" className="pt-4">
            <ModelSettingsTab />
          </TabsContent>
        </Tabs>
      </main>
    </div>
  );
}

// ──────────────────────────────────────────────────────────
// Eval Criteria tab — the fixed 5 criteria behind the metric grid.
// Built-ins: editable instructions + reset. Custom: label + instructions + enable toggle.
// ──────────────────────────────────────────────────────────

function EvalCriteriaTab() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useListEvalCriteria();
  const criteria: EvalCriterionOut[] = data?.data ?? [];
  const update = useUpdateEvalCriterion();
  const reset = useResetEvalCriterion();

  // Local edit buffers keyed by criterion key.
  const [drafts, setDrafts] = useState<Record<string, { label: string; instructions: string }>>({});
  const invalidate = () => queryClient.invalidateQueries({ queryKey: listEvalCriteriaKey() });

  function draftFor(c: EvalCriterionOut) {
    return drafts[c.key] ?? { label: c.label, instructions: c.instructions };
  }
  function setDraft(key: string, patch: Partial<{ label: string; instructions: string }>) {
    setDrafts((d) => ({ ...d, [key]: { ...(d[key] ?? {}), ...patch } as { label: string; instructions: string } }));
  }

  function save(c: EvalCriterionOut) {
    const d = draftFor(c);
    const body: { instructions?: string; label?: string } = {};
    if (d.instructions !== c.instructions) body.instructions = d.instructions;
    if (c.is_custom && d.label !== c.label) body.label = d.label;
    if (Object.keys(body).length === 0) { toast.info("No changes"); return; }
    if (!d.instructions.trim()) { toast.error("Instructions cannot be empty"); return; }
    update.mutate(
      { params: { key: c.key }, data: body },
      { onSuccess: () => { invalidate(); toast.success(`${c.label} saved`); },
        onError: (e) => toast.error(String(e)) },
    );
  }
  function toggleEnabled(c: EvalCriterionOut, enabled: boolean) {
    update.mutate(
      { params: { key: c.key }, data: { enabled } },
      { onSuccess: () => { invalidate(); toast.success(enabled ? `${c.label} enabled` : `${c.label} disabled`); },
        onError: (e) => toast.error(String(e)) },
    );
  }
  function doReset(c: EvalCriterionOut) {
    reset.mutate(
      { key: c.key },
      { onSuccess: (res) => { invalidate(); setDraft(c.key, { label: res.data.label, instructions: res.data.instructions }); toast.success(`${c.label} reset to default`); },
        onError: (e) => toast.error(String(e)) },
    );
  }

  if (isLoading) return <p className="text-sm text-muted-foreground">Loading…</p>;

  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        These five criteria score every generated image (shown as the metric grid on each image).
        They apply with or without a brand kit; a kit's rules are judged separately and shown as
        Brand kit rules in the image details. Compose images are also checked for exact copy, an
        unaltered logo and matching products, shown as Compose checks. Edit the instructions to tune scoring; the Custom criterion is yours to define and is off
        until you enable it. Keep the <code className="text-xs bg-muted px-1 py-0.5 rounded">{"{{ trace }}"}</code> placeholder
        in the instructions — it's how the judge sees the generated image.
      </p>
      {criteria.map((c) => {
        const d = draftFor(c);
        return (
          <div key={c.key} className="rounded-md border border-border p-3 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                {c.is_custom ? (
                  <Input
                    className="h-7 w-40 text-sm font-medium"
                    value={d.label}
                    onChange={(e) => setDraft(c.key, { label: e.target.value })}
                    placeholder="Custom label"
                  />
                ) : (
                  <span className="font-medium text-sm">{c.label}</span>
                )}
                {c.is_custom && <Badge variant="secondary">Custom</Badge>}
                {!c.enabled && <Badge variant="outline">Disabled</Badge>}
              </div>
              <div className="flex items-center gap-2">
                {c.is_custom && (
                  <Button variant="outline" size="sm" onClick={() => toggleEnabled(c, !c.enabled)}>
                    {c.enabled ? "Disable" : "Enable"}
                  </Button>
                )}
                {!c.is_custom && (
                  <Button variant="ghost" size="sm" onClick={() => doReset(c)}>Reset</Button>
                )}
                <Button size="sm" onClick={() => save(c)} disabled={update.isPending}>
                  <Save className="h-3.5 w-3.5 mr-1" /> Save
                </Button>
              </div>
            </div>
            <Textarea
              className="text-xs font-mono"
              rows={4}
              value={d.instructions}
              onChange={(e) => setDraft(c.key, { instructions: e.target.value })}
            />
          </div>
        );
      })}
    </div>
  );
}

// ──────────────────────────────────────────────────────────
// Brand Kits tab (stored as style guidelines: rules + logo, palette, typography)
// ──────────────────────────────────────────────────────────

function BrandLogo({ kit, onChanged }: { kit: StyleGuidelineOut; onChanged: () => void }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);

  async function send(method: "POST" | "DELETE", file?: File) {
    setBusy(true);
    try {
      const body = file ? new FormData() : undefined;
      if (file) body!.set("logo", file);
      const res = await fetch(`/api/style-guidelines/${kit.id}/logo`, { method, body });
      if (!res.ok) throw new Error(await res.text());
      toast.success(file ? "Logo uploaded" : "Logo removed");
      onChanged();
    } catch (e) {
      toast.error(`Logo update failed: ${e}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex items-center gap-2">
      {kit.logo_path ? (
        <img
          src={`/api/style-guidelines/${kit.id}/logo?v=${encodeURIComponent(kit.updated_at ?? "")}`}
          alt={`${kit.name} logo`}
          className="h-10 w-16 object-contain rounded border"
          style={CHECKERBOARD_STYLE}
        />
      ) : (
        <div className="h-10 w-16 rounded border border-dashed text-[10px] text-muted-foreground flex items-center justify-center">
          No logo
        </div>
      )}
      <input
        ref={inputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) send("POST", file);
          e.target.value = "";
        }}
      />
      <Button variant="outline" size="sm" className="h-7 text-xs" disabled={busy} onClick={() => inputRef.current?.click()}>
        {kit.logo_path ? "Replace" : "Upload logo"}
      </Button>
      {kit.logo_path && (
        <Button variant="ghost" size="sm" className="h-7 text-xs" disabled={busy} onClick={() => send("DELETE")}>
          Remove
        </Button>
      )}
    </div>
  );
}

function StyleGuidelinesTab() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useListStyleGuidelines();
  const guidelines: StyleGuidelineOut[] = data?.data ?? [];

  const createMutation = useCreateStyleGuideline();
  const updateMutation = useUpdateStyleGuideline();

  const [editing, setEditing] = useState<StyleGuidelineOut | null>(null);
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<StyleGuidelineOut | null>(null);

  function invalidate() {
    queryClient.invalidateQueries({ queryKey: listStyleGuidelinesKey() });
  }

  async function handleDelete(g: StyleGuidelineOut) {
    try {
      const res = await fetch(`/api/style-guidelines/${g.id}`, { method: "DELETE" });
      if (!res.ok) throw new Error(await res.text());
      toast.success(`Deleted "${g.name}"`);
      setDeleting(null);
      invalidate();
    } catch (e) {
      toast.error(`Delete failed: ${e}`);
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-4">
        <div className="text-sm text-muted-foreground space-y-1">
          <p>A brand kit does two jobs:</p>
          <ul className="list-disc pl-5 space-y-0.5">
            <li>
              <span className="font-medium text-foreground">Compose</span> puts its logo, brand
              colours and typography into the creative.
            </li>
            <li>
              <span className="font-medium text-foreground">The judges</span> score images against
              its rules. Single, Edit, Compose and Adapt images are scored when they're generated,
              Batch images when you run Analyze Images. Re-analysis uses the kit's current rules and
              never erases an existing verdict. The rules don't change what's generated.
            </li>
          </ul>
          <p>Mark one kit as default to pre-select it on the Generate page.</p>
        </div>
        <Button size="sm" className="shrink-0" onClick={() => setCreating(true)}>
          <Plus className="h-4 w-4 mr-1" />New
        </Button>
      </div>

      {isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
      {!isLoading && guidelines.length === 0 && (
        <div className="border border-dashed rounded-lg p-8 text-center text-sm text-muted-foreground">
          No brand kits yet. Click <span className="font-medium text-foreground">New</span> to create one.
        </div>
      )}

      <div className="space-y-2">
        {guidelines.map((g) => (
          <div
            key={g.id}
            className="border rounded-md p-3 hover:border-foreground/30 transition-colors"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 mb-0.5">
                  <span className="font-medium text-sm truncate">{g.name}</span>
                  {g.is_default && (
                    <Badge variant="secondary" className="text-[10px] uppercase">Default</Badge>
                  )}
                </div>
                <p className="text-xs text-muted-foreground line-clamp-2 whitespace-pre-line">
                  <span className="font-medium text-foreground">Judges check: </span>
                  {g.body || <span className="italic">no rules</span>}
                </p>
                {((g.palette ?? []).length > 0 || g.typography) && (
                  <div className="flex items-center gap-1.5 mt-1.5">
                    <span className="text-xs font-medium text-foreground">Compose uses:</span>
                    {(g.palette ?? []).map((colour) => (
                      <span
                        key={colour}
                        title={colour}
                        className="h-4 w-4 rounded-full border"
                        style={{ backgroundColor: colour }}
                      />
                    ))}
                    {g.typography && (
                      <span className="text-[11px] text-muted-foreground truncate ml-1">{g.typography}</span>
                    )}
                  </div>
                )}
                <div className="mt-2">
                  <BrandLogo kit={g} onChanged={invalidate} />
                </div>
              </div>
              <div className="flex gap-1 shrink-0">
                <Button variant="ghost" size="icon" className="h-7 w-7" onClick={() => setEditing(g)}>
                  <Pencil className="h-3.5 w-3.5" />
                </Button>
                <Button variant="ghost" size="icon" className="h-7 w-7" onClick={() => setDeleting(g)}>
                  <Trash2 className="h-3.5 w-3.5 text-red-600 dark:text-red-400" />
                </Button>
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Create dialog */}
      <GuidelineDialog
        open={creating}
        onOpenChange={(o) => !o && setCreating(false)}
        title="New brand kit"
        initial={{ ...EMPTY_GUIDELINE, is_default: guidelines.length === 0 }}
        onSubmit={async (form) => {
          await createMutation.mutateAsync(form);
          toast.success(`Created "${form.name}"`);
          invalidate();
          setCreating(false);
        }}
        submitting={createMutation.isPending}
      />

      {/* Edit dialog */}
      <GuidelineDialog
        open={editing !== null}
        onOpenChange={(o) => !o && setEditing(null)}
        title="Edit brand kit"
        initial={
          editing
            ? {
                name: editing.name,
                body: editing.body,
                is_default: editing.is_default,
                palette: editing.palette ?? [],
                typography: editing.typography ?? "",
              }
            : null
        }
        onSubmit={async (form) => {
          if (!editing) return;
          await updateMutation.mutateAsync({
            params: { guideline_id: editing.id },
            data: form,
          });
          toast.success(`Updated "${form.name}"`);
          invalidate();
          setEditing(null);
        }}
        submitting={updateMutation.isPending}
      />

      {/* Delete confirmation — matches the image-dialog delete pattern */}
      <Dialog open={deleting !== null} onOpenChange={(o) => !o && setDeleting(null)}>
        <DialogContent>
          <DialogTitle>Delete brand kit "{deleting?.name}"?</DialogTitle>
          <DialogDescription>
            Images already scored against this kit keep their verdict. New images and re-analysis
            won't use it. Cannot be undone.
          </DialogDescription>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleting(null)}>Cancel</Button>
            <Button
              variant="destructive"
              className="text-white"
              onClick={() => deleting && handleDelete(deleting)}
            >
              Delete
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

interface GuidelineForm {
  name: string;
  body: string;
  is_default: boolean;
  palette: string[];
  typography: string;
}

const EMPTY_GUIDELINE: GuidelineForm = { name: "", body: "", is_default: false, palette: [], typography: "" };

// Comma/space separated hex colours → unique list (the backend validates and upper-cases).
function parsePalette(text: string): string[] {
  return Array.from(new Set(text.split(/[\s,]+/).map((c) => c.trim()).filter(Boolean)));
}

function GuidelineDialog({
  open,
  onOpenChange,
  title,
  initial,
  onSubmit,
  submitting,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  initial: GuidelineForm | null;
  onSubmit: (form: GuidelineForm) => Promise<void>;
  submitting: boolean;
}) {
  const [form, setForm] = useState<GuidelineForm>(EMPTY_GUIDELINE);
  const [paletteText, setPaletteText] = useState("");

  useEffect(() => {
    if (initial) {
      setForm(initial);
      setPaletteText(initial.palette.join(", "));
    }
  }, [initial]);

  async function handleSubmit() {
    if (!form.name.trim()) {
      toast.error("Name is required");
      return;
    }
    try {
      await onSubmit({ ...form, name: form.name.trim(), palette: parsePalette(paletteText) });
    } catch (e) {
      toast.error(`Failed: ${e}`);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogTitle>{title}</DialogTitle>
        <div className="space-y-4 py-2">
          <div className="space-y-1.5">
            <Label htmlFor="g-name">Name</Label>
            <Input
              id="g-name"
              value={form.name}
              onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
              placeholder="e.g. Databricks brand"
            />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center gap-1.5">
              <Label htmlFor="g-body">Rules the judges check</Label>
              <ScopeChip icon={ClipboardCheck}>Scoring</ScopeChip>
            </div>
            <Textarea
              id="g-body"
              value={form.body}
              onChange={(e) => setForm((f) => ({ ...f, body: e.target.value }))}
              placeholder={"Do / don't rules, e.g.\n- The logo sits top-left and is never recoloured\n- Warm, natural lighting\n- No competitor products"}
              rows={8}
              className="resize-y text-xs font-mono"
            />
            <p className="text-[11px] text-muted-foreground">
              Single, Edit, Compose and Adapt images made with this kit are scored against these rules
              when they're generated, Batch images when you run Analyze Images. Re-analysis uses the
              current rules. They don't change what's generated.
            </p>
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center gap-1.5">
              <Label htmlFor="g-palette">Brand colours</Label>
              <ScopeChip icon={Sparkles}>Compose only</ScopeChip>
            </div>
            <div className="flex items-center gap-2">
              <Input
                id="g-palette"
                value={paletteText}
                onChange={(e) => setPaletteText(e.target.value)}
                placeholder="#FF3621, #1B3139"
                className="font-mono text-xs"
              />
              <div className="flex gap-1 shrink-0">
                {parsePalette(paletteText).map((colour) => (
                  <span key={colour} className="h-5 w-5 rounded-full border" style={{ backgroundColor: colour }} />
                ))}
              </div>
            </div>
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center gap-1.5">
              <Label htmlFor="g-typography">Typography</Label>
              <ScopeChip icon={Sparkles}>Compose only</ScopeChip>
            </div>
            <Input
              id="g-typography"
              value={form.typography}
              onChange={(e) => setForm((f) => ({ ...f, typography: e.target.value }))}
              placeholder="e.g. Bold geometric sans-serif headlines, light body text"
            />
          </div>
          <p className="text-[11px] text-muted-foreground">
            Logo (Compose only): add it from the brand kit list after saving.
          </p>
          <label className="flex items-center gap-2 text-sm cursor-pointer select-none">
            <input
              type="checkbox"
              checked={form.is_default}
              onChange={(e) => setForm((f) => ({ ...f, is_default: e.target.checked }))}
              className="rounded border-input"
            />
            <span>Set as default (pre-selected on the Generate page)</span>
          </label>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={submitting}>Cancel</Button>
          <Button onClick={handleSubmit} disabled={submitting}>
            <Save className="h-4 w-4 mr-2" />
            {submitting ? "Saving…" : "Save"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ──────────────────────────────────────────────────────────
// Model Settings tab (moved from the gear dialog on Generate)
// ──────────────────────────────────────────────────────────

function ModelSettingsTab() {
  const { data: settingsData } = useGetSettings();
  const { data: imageModelsData } = useListImageModels();
  const imageModels = imageModelsData?.data ?? [];
  const updateSettingsMutation = useUpdateSettings();
  const [form, setForm] = useState<Partial<SettingsOut>>({});

  useEffect(() => {
    if (settingsData?.data) setForm(settingsData.data);
  }, [settingsData]);

  function handleSave() {
    updateSettingsMutation.mutate(form as SettingsUpdate, {
      onSuccess: () => {
        // Also make it this browser's Generate-page pick — that pick is sent per request,
        // so it wins over the server default.
        if (form.image_model) localStorage.setItem(IMAGE_MODEL_STORAGE_KEY, form.image_model);
        toast.success("Settings saved");
      },
      onError: (err: { message?: string }) => toast.error(`Failed: ${err.message ?? "unknown"}`),
    });
  }

  if (!settingsData?.data) {
    return <p className="text-sm text-muted-foreground">Loading…</p>;
  }

  return (
    <div className="max-w-md space-y-4">
      <div className="space-y-1.5">
        <Label>Language Model</Label>
        <Select value={form.model_name ?? ""} onValueChange={(v) => setForm((f) => ({ ...f, model_name: v }))}>
          <SelectTrigger><SelectValue /></SelectTrigger>
          <SelectContent>
            {/* The first option is image_gen.DEFAULT_LANGUAGE_MODEL (test_default_models_sync). */}
            <SelectItem value="databricks-gpt-6-1-terra">GPT-6.1 Terra</SelectItem>
            <SelectItem value="databricks-gpt-5-5">GPT-5.5</SelectItem>
            <SelectItem value="databricks-gpt-5-2">GPT-5.2</SelectItem>
            <SelectItem value="databricks-claude-sonnet-4-5">Claude Sonnet 4.5</SelectItem>
            <SelectItem value="databricks-meta-llama-3-3-70b-instruct">Llama 3.3 70B</SelectItem>
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">
          Runs image generation, analysis and prompt enhancement. The judges stay on the model the
          app started with.
        </p>
      </div>
      <div className="space-y-1.5">
        <Label>Default Image Model</Label>
        <Select value={form.image_model ?? ""} onValueChange={(v) => setForm((f) => ({ ...f, image_model: v }))}>
          <SelectTrigger>
            {/* Label rendered directly — the model list loads async. */}
            <span>{imageModels.find((m) => m.id === form.image_model)?.label ?? form.image_model}</span>
          </SelectTrigger>
          <SelectContent>
            {imageModels.map((m) => (
              <SelectItem key={m.id} value={m.id}>
                {m.label} <span className="text-muted-foreground">· {m.description}</span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">Pre-selected on the Generate page; can be changed per generation there.</p>
      </div>
      <div className="space-y-1.5">
        <Label>Generate Volume</Label>
        <input
          className="w-full px-3 py-2 text-sm border rounded-md bg-background font-mono"
          value={form.vision_volume ?? ""}
          onChange={(e) => setForm((f) => ({ ...f, vision_volume: e.target.value }))}
        />
        <p className="text-xs text-muted-foreground">UC Volume where generated images are saved.</p>
      </div>
      <div className="pt-2">
        <Button onClick={handleSave} disabled={updateSettingsMutation.isPending}>
          <Save className="h-4 w-4 mr-2" />
          {updateSettingsMutation.isPending ? "Saving…" : "Save"}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground pt-2">
        <Sparkles className="h-3 w-3 inline mr-1" />
        Changes apply to new generations.
      </p>
    </div>
  );
}
