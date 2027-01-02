/**
 * ImageDialog — unified image detail dialog.
 * Shows image, metadata, sharing (owner / Shared status) and actions: Delete, Edit, Compose,
 * Adapt, Download. Delete and Analyze are for the image's owner (or an admin).
 */
import { useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { useQueryClient } from "@tanstack/react-query";
import { getBatchDetailKey, listBatchesKey, listFoldersKey, useMe } from "@/lib/api";
import { SharingPanel } from "@/components/sharing-panel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { Copy, Crop, Download, Edit3, Layers, Search, Sparkles, Trash2 } from "lucide-react";
import { toast } from "sonner";

// The built-in numeric metric dimensions (purpose_fit is merged into prompt_adherence and no
// longer displayed, but kept optional for backward-compat with older rows).
export type MetricScores = {
  quality: number;
  prompt_adherence: number;
  purpose_fit?: number;
  text_legibility: number;
  safe_content: number;
};

export type ImageMetrics = MetricScores & {
  // Per-dimension judge rationales (keyed by metric key), nested by the backend under
  // metrics._rationales. Present only when MLflow judges ran; shown as a hover tooltip.
  _rationales?: Record<string, string>;
  // The user-defined "Custom" criterion result (only when enabled + scored).
  _custom?: { label: string; score: number | null; rationale?: string | null };
};

export type ImageDialogImage = {
  id: number;
  batch_id: string;
  image_name: string | null;
  prompt: string | null;
  status: string | null;
  volume_path: string | null;
  variation_label: string | null;
  folder?: string | null;
  description: string | null;
  tags: string[];
  thumbnail_path: string | null;
  version_count?: number;
  reference_image_path?: string | null;
  input_image_path?: string | null;
  // Eval fields populated by ImageAnalyzer
  evaluation?: string | null;
  metrics?: ImageMetrics | null;
  missing_elements?: string[];
  safety_flags?: string[];
  brand_conflicts?: string[];
  improved_prompt?: string | null;
  criteria_evaluation?: string | null;
  // Model that produced the image; null for older rows, "ingested" for imports.
  image_model?: string | null;
  // How it was made and the brand kit it was scored against (null when no kit was recorded);
  // brand_kit_name is null when that kit has since been deleted.
  batch_mode?: string | null;
  brand_kit_id?: number | null;
  brand_kit_name?: string | null;
  // Per-user galleries: the owner (null = legacy, owner unknown) and the Shared folder the image
  // is published to (null = private to its owner).
  owner_email?: string | null;
  shared_folder?: string | null;
  published_by?: string | null;
};

// The four fixed built-in cells. The 5th cell ("Custom") is rendered dynamically from
// metrics._custom only when the user has enabled + defined it. Purpose is merged into Prompt.
const METRIC_LABELS: { key: keyof MetricScores; label: string }[] = [
  { key: "quality", label: "Quality" },
  { key: "prompt_adherence", label: "Prompt" },
  { key: "text_legibility", label: "Text" },
  { key: "safe_content", label: "Safe" },
];

function metricColor(score: number): string {
  if (score >= 4) return "bg-green-500/15 text-green-700 dark:text-green-400 border-green-500/30";
  if (score >= 3) return "bg-yellow-500/15 text-yellow-700 dark:text-yellow-400 border-yellow-500/30";
  return "bg-red-500/15 text-red-700 dark:text-red-400 border-red-500/30";
}

// What the judges' verdict and conflicts list checked. Compose images are also checked against
// Compose's own rules (exact copy, unaltered logo, matching products), with or without a kit.
// Images made before the kit was recorded for every mode have no kit id, so they get the plain
// label.
function verdictLabels(img: ImageDialogImage): { verdict: string; conflicts: string } {
  const compose = img.batch_mode === "compose";
  if (img.brand_kit_id == null) {
    // New Compose images without a kit have no conflicts; only older ones can show this list.
    return compose
      ? { verdict: "Compose checks", conflicts: "Conflicts" }
      : { verdict: "Brand kit rules", conflicts: "Brand kit conflicts" };
  }
  const kit = img.brand_kit_name ? ` · ${img.brand_kit_name}` : " (kit deleted)";
  return {
    verdict: `${compose ? "Brand kit rules and Compose checks" : "Brand kit rules"}${kit}`,
    conflicts: "Brand kit conflicts",
  };
}

function imageSrc(img: ImageDialogImage): string {
  // Single-gen images (have thumbnail_path) are served via gallery endpoint
  if (img.thumbnail_path) {
    return `/api/gallery/${img.batch_id}/${img.id}/file`;
  }
  // Batch images served via batch-images endpoint
  if (img.volume_path) {
    const lastSlash = img.volume_path.lastIndexOf("/");
    const filename = lastSlash >= 0 ? img.volume_path.substring(lastSlash + 1) : img.volume_path;
    return `/api/batch-images/${img.batch_id}/${filename}`;
  }
  return `/api/batch-images/${img.batch_id}/${img.image_name}_generated.jpeg`;
}

interface ImageDialogProps {
  image: ImageDialogImage | null;
  open: boolean;
  onClose: () => void;
  onDeleted?: () => void;
  onFindSimilar?: (image: ImageDialogImage) => void;
}

export function ImageDialog({ image, open, onClose, onDeleted, onFindSimilar }: ImageDialogProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: meData } = useMe();
  const me = meData?.data;

  const [showDelete, setShowDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [lightbox, setLightbox] = useState(false);

  function invalidateAll() {
    queryClient.invalidateQueries({ queryKey: ["/api/gallery"] });
    queryClient.invalidateQueries({ queryKey: listBatchesKey() });
    queryClient.invalidateQueries({ queryKey: listFoldersKey() });
    if (image?.batch_id) {
      queryClient.invalidateQueries({ queryKey: getBatchDetailKey({ batch_id: image.batch_id }) });
    }
  }

  async function handleDelete() {
    if (!image) return;
    setDeleting(true);
    try {
      const res = await fetch(`/api/gallery/${image.batch_id}/${image.id}`, { method: "DELETE" });
      if (!res.ok) throw new Error(await res.text());
      toast.success("Image deleted");
      setShowDelete(false);
      onClose();
      onDeleted?.();
      invalidateAll();
    } catch (e) {
      toast.error(`Failed to delete: ${e}`);
    } finally {
      setDeleting(false);
    }
  }

  async function handleAnalyze() {
    if (!image) return;
    setAnalyzing(true);
    try {
      const res = await fetch(
        `/api/gallery/${image.batch_id}/${image.id}/analyze`,
        { method: "POST" },
      );
      if (!res.ok) throw new Error(await res.text());
      toast.success("Analysis complete");
      invalidateAll();
      onClose();
    } catch (e) {
      toast.error(`Analyze failed: ${e}`);
    } finally {
      setAnalyzing(false);
    }
  }

  async function handleEdit() {
    if (!image) return;
    try {
      // Fetch the generated image
      const src = imageSrc(image);
      const res = await fetch(src);
      if (!res.ok) throw new Error("Failed to fetch image");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const filename = image.image_name ?? "image";
      const ext = image.volume_path?.match(/\.\w+$/)?.[0] ?? ".png";
      sessionStorage.setItem("edit-image-blob-url", url);
      sessionStorage.setItem("edit-image-filename", `${filename}${ext}`);
      sessionStorage.setItem("edit-image-prompt", image.prompt ?? "");
      sessionStorage.setItem("edit-source-batch-id", image.batch_id);
      sessionStorage.setItem("edit-source-image-id", String(image.id));
      // Pre-select the source's folder on the Generate form so edits land
      // alongside the original by default. User can still change it.
      // (Only for my own images: someone else's folder name means nothing in my gallery.)
      if (image.folder && image.owner_email === me?.email) sessionStorage.setItem("edit-source-folder", image.folder);
      else sessionStorage.removeItem("edit-source-folder");

      // Also fetch reference image if available (from batch)
      const refPath = image.reference_image_path;
      if (refPath) {
        try {
          const refRes = await fetch(`/api/batch-images/source?path=${encodeURIComponent(refPath)}`);
          if (refRes.ok) {
            const refBlob = await refRes.blob();
            sessionStorage.setItem("edit-ref-blob-url", URL.createObjectURL(refBlob));
            sessionStorage.setItem("edit-ref-filename", refPath.split("/").pop() ?? "reference.png");
          }
        } catch { /* reference is optional */ }
      }

      // Also fetch original input image if available
      const inputPath = image.input_image_path;
      if (inputPath) {
        try {
          const inputRes = await fetch(`/api/batch-images/source?path=${encodeURIComponent(inputPath)}`);
          if (inputRes.ok) {
            const inputBlob = await inputRes.blob();
            sessionStorage.setItem("edit-input-blob-url", URL.createObjectURL(inputBlob));
            sessionStorage.setItem("edit-input-filename", inputPath.split("/").pop() ?? "input.png");
          }
        } catch { /* input is optional */ }
      }

      navigate({ to: "/generate" });
      onClose();
    } catch (e) {
      toast.error(`Failed to load image for editing: ${e}`);
    }
  }

  // Hand the image to the Generate page's Compose mode as its first product.
  async function handleUseInCompose() {
    if (!image) return;
    try {
      const res = await fetch(imageSrc(image));
      if (!res.ok) throw new Error("Failed to fetch image");
      const blob = await res.blob();
      const ext = image.volume_path?.match(/\.\w+$/)?.[0] ?? ".png";
      sessionStorage.setItem("compose-product-blob-url", URL.createObjectURL(blob));
      sessionStorage.setItem("compose-product-filename", `${image.image_name ?? "product"}${ext}`);
      navigate({ to: "/generate" });
      onClose();
    } catch (e) {
      toast.error(`Failed to load image for Compose: ${e}`);
    }
  }

  // Open the Generate page's Adapt-to-formats dialog for this saved image (read server-side).
  function handleAdapt() {
    if (!image) return;
    sessionStorage.setItem("adapt-source-batch-id", image.batch_id);
    sessionStorage.setItem("adapt-source-image-id", String(image.id));
    if (image.folder && image.owner_email === me?.email) sessionStorage.setItem("adapt-source-folder", image.folder);
    else sessionStorage.removeItem("adapt-source-folder");
    navigate({ to: "/generate" });
    onClose();
  }

  if (!image) return null;

  const displayName = image.variation_label || image.image_name?.replace(/_/g, " ") || "Image";
  const src = imageSrc(image);
  // Vector (SVG) rows skip the raster pipeline: no edit / analyze / compose / adapt.
  const isVector = image.volume_path?.toLowerCase().endsWith(".svg") ?? false;
  const labels = verdictLabels(image);
  // Changing or deleting an image is for its owner, or an admin (who can moderate Shared).
  const canManage = !!me && (image.owner_email === me.email || me.is_admin);

  return (
    <>
      {/* Main image dialog */}
      <Dialog open={open && !showDelete} onOpenChange={(o) => !o && onClose()}>
        <DialogContent className="max-w-4xl max-h-[90vh] overflow-y-auto">
          <DialogTitle className="flex items-center gap-2 pr-8">
            <span className="truncate">{displayName}</span>
            {image.image_model?.startsWith("gpt-image") && (
              <Badge variant="outline" className="text-xs font-normal shrink-0">{image.image_model}</Badge>
            )}
          </DialogTitle>
          <div className="grid md:grid-cols-2 gap-4">
            <img
              src={src}
              alt={displayName}
              className="w-full rounded-lg object-contain max-h-[60vh] cursor-zoom-in"
              title="Click to view full resolution"
              onClick={() => setLightbox(true)}
            />
            <div className="space-y-3 text-sm">
              <SharingPanel image={image} />
              {image.prompt && (
                <div>
                  <p className="font-medium text-muted-foreground mb-1">Prompt</p>
                  <p className="text-foreground text-xs">{image.prompt}</p>
                </div>
              )}
              {image.description && (
                <div>
                  <p className="font-medium text-muted-foreground mb-1">Description</p>
                  <p className="text-foreground text-xs">{image.description}</p>
                </div>
              )}
              {(image.tags ?? []).length > 0 && (
                <div>
                  <p className="font-medium text-muted-foreground mb-1">Tags</p>
                  <div className="flex flex-wrap gap-1">
                    {image.tags.map((tag) => (
                      <Badge key={tag} variant="secondary" className="text-xs">{tag}</Badge>
                    ))}
                  </div>
                </div>
              )}
              {image.metrics && (() => {
                // 4 built-in cells + a 5th "Custom" cell only when the user's custom criterion
                // ran (metrics._custom present with a score).
                const custom = image.metrics?._custom;
                const hasCustom = !!custom && custom.score != null;
                const cols = METRIC_LABELS.length + (hasCustom ? 1 : 0);
                return (
                <div>
                  <p className="font-medium text-muted-foreground mb-1">Evaluation</p>
                  <div className={`grid gap-1 mb-2 ${cols === 5 ? "grid-cols-5" : "grid-cols-4"}`}>
                    {METRIC_LABELS.map(({ key, label }) => {
                      const score = image.metrics?.[key] ?? 0;
                      const rationale = image.metrics?._rationales?.[key];
                      return (
                        <div
                          key={key}
                          className={`flex flex-col items-center gap-0.5 rounded-md border px-1 py-1.5 ${metricColor(score)} ${rationale ? "cursor-help" : ""}`}
                          title={rationale ? `${label}: ${score}/5\n\n${rationale}` : `${label}: ${score}/5`}
                        >
                          <span className="text-[10px] font-medium uppercase tracking-wide leading-none">{label}</span>
                          <span className="text-sm font-semibold leading-none">{score}</span>
                        </div>
                      );
                    })}
                    {hasCustom && (
                      <div
                        className={`flex flex-col items-center gap-0.5 rounded-md border px-1 py-1.5 ${metricColor(custom!.score!)} ${custom!.rationale ? "cursor-help" : ""}`}
                        title={custom!.rationale ? `${custom!.label}: ${custom!.score}/5\n\n${custom!.rationale}` : `${custom!.label}: ${custom!.score}/5`}
                      >
                        <span className="text-[10px] font-medium uppercase tracking-wide leading-none truncate max-w-full">{custom!.label}</span>
                        <span className="text-sm font-semibold leading-none">{custom!.score}</span>
                      </div>
                    )}
                  </div>
                  {image.evaluation && (
                    <p className="text-foreground text-xs leading-snug">{image.evaluation}</p>
                  )}
                </div>
                );
              })()}
              {image.metrics && (() => {
                // The 5 scores (with per-dimension hover rationales) convey what's weak, so
                // there's no separate "issues" list. We surface only: (a) an improved prompt —
                // the backend guarantees one whenever a dimension scored weak (see
                // ImageEvaluator.score_image), and (b) genuine safety/brand flags, shown inline
                // only when present (these aren't captured by the numeric scores).
                const safety = image.safety_flags ?? [];
                const brand = image.brand_conflicts ?? [];
                return (
                  <>
                    {(safety.length > 0 || brand.length > 0) && (
                      <div className="text-xs rounded-md border border-red-500/30 bg-red-500/5 p-2 space-y-1">
                        {safety.length > 0 && (
                          <div>
                            <p className="text-[10px] uppercase tracking-wide text-red-600 dark:text-red-400">Safety</p>
                            <ul className="list-disc list-inside text-foreground">
                              {safety.map((s, i) => <li key={i}>{s}</li>)}
                            </ul>
                          </div>
                        )}
                        {brand.length > 0 && (
                          <div>
                            <p className="text-[10px] uppercase tracking-wide text-red-600 dark:text-red-400">{labels.conflicts}</p>
                            <ul className="list-disc list-inside text-foreground">
                              {brand.map((s, i) => <li key={i}>{s}</li>)}
                            </ul>
                          </div>
                        )}
                      </div>
                    )}
                    {image.improved_prompt && (
                      <details className="text-xs" open>
                        <summary className="font-medium text-muted-foreground cursor-pointer hover:text-foreground">
                          Improved prompt
                        </summary>
                        <div className="mt-1.5 rounded-md border border-blue-500/30 bg-blue-500/5 p-2 text-foreground space-y-1.5">
                          <p className="leading-snug">{image.improved_prompt}</p>
                          <button
                            className="inline-flex items-center gap-1 text-[11px] text-blue-700 dark:text-blue-400 hover:underline"
                            onClick={() => { navigator.clipboard.writeText(image.improved_prompt!); toast.success("Improved prompt copied"); }}
                          >
                            <Copy className="h-3 w-3" /> Copy
                          </button>
                        </div>
                      </details>
                    )}
                  </>
                );
              })()}
              {image.criteria_evaluation && (
                <div>
                  {/* The judges' verdict on the brand kit's rules and, for Compose, its checks. */}
                  <p className="font-medium text-muted-foreground mb-1">{labels.verdict}</p>
                  <p className="text-foreground text-xs whitespace-pre-line">{image.criteria_evaluation}</p>
                </div>
              )}
              {image.volume_path && (
                <div>
                  <p className="font-medium text-muted-foreground mb-1">Volume Path</p>
                  <div className="flex items-center gap-1">
                    <p className="text-xs font-mono text-muted-foreground truncate">{image.volume_path}</p>
                    <button className="shrink-0 text-muted-foreground hover:text-foreground" onClick={() => { navigator.clipboard.writeText(image.volume_path!); toast.success("Copied!"); }}>
                      <Copy className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
          <DialogFooter className="flex flex-wrap gap-2 sm:justify-between">
            {canManage ? (
              <Button variant="destructive" size="sm" className="text-white" onClick={() => setShowDelete(true)}>
                <Trash2 className="h-4 w-4 mr-1" />Delete
              </Button>
            ) : <span />}
            <div className="flex flex-wrap gap-2">
              {!isVector && canManage && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={handleAnalyze}
                  disabled={analyzing}
                  title={image.metrics ? "Re-run analyzer + embedder" : "Run analyzer + embedder for this image"}
                >
                  <Sparkles className="h-4 w-4 mr-1" />
                  {analyzing ? "Analyzing…" : image.metrics ? "Re-analyze" : "Analyze"}
                </Button>
              )}
              {onFindSimilar && !isVector && (
                <Button variant="outline" size="sm" onClick={() => onFindSimilar(image)}>
                  <Search className="h-4 w-4 mr-1" />Find similar
                </Button>
              )}
              {!isVector && (
                <>
                  <Button variant="outline" size="sm" onClick={handleEdit}>
                    <Edit3 className="h-4 w-4 mr-1" />Edit
                  </Button>
                  <Button variant="outline" size="sm" onClick={handleUseInCompose} title="Use as the product in Compose">
                    <Layers className="h-4 w-4 mr-1" />Compose
                  </Button>
                  <Button variant="outline" size="sm" onClick={handleAdapt} title="Re-lay out for other marketing formats">
                    <Crop className="h-4 w-4 mr-1" />Adapt
                  </Button>
                </>
              )}
              <Button variant="outline" size="sm" asChild>
                <a href={imageSrc(image)} download={image.image_name ?? "image"}>
                  <Download className="h-4 w-4 mr-1" />Download
                </a>
              </Button>
            </div>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Full-resolution lightbox — nested Dialog so it plays nicely with the parent's focus trap */}
      <Dialog open={lightbox} onOpenChange={setLightbox}>
        <DialogContent
          hideClose
          className="!max-w-[98vw] !w-auto max-h-[98vh] !p-0 border-0 bg-transparent shadow-none sm:rounded-none data-[state=open]:zoom-in-100 data-[state=closed]:zoom-out-100 [&>button[type='button']]:hidden"
        >
          <DialogTitle className="sr-only">{displayName} — full resolution</DialogTitle>
          <img
            src={src}
            alt={displayName}
            className="max-w-full max-h-[98vh] object-contain cursor-zoom-out"
            onClick={() => setLightbox(false)}
          />
        </DialogContent>
      </Dialog>

      {/* Delete confirmation */}
      <Dialog open={showDelete} onOpenChange={(o) => !o && setShowDelete(false)}>
        <DialogContent>
          <DialogTitle>Delete image?</DialogTitle>
          <DialogDescription>
            This will permanently delete the image and its files from the volume
            {image.shared_folder ? ", and remove it from Shared for everyone" : ""}.
          </DialogDescription>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowDelete(false)} disabled={deleting}>Cancel</Button>
            <Button variant="destructive" className="text-white" onClick={handleDelete} disabled={deleting}>
              {deleting ? "Deleting..." : "Delete"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
