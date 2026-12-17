from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from .. import __version__


class VersionOut(BaseModel):
    version: str

    @classmethod
    def from_metadata(cls):
        return cls(version=__version__)


# --- Batch models ---

class VariationItem(BaseModel):
    label: str
    prompt: str


class BatchCreate(BaseModel):
    batch_name: str = ""
    batch_mode: str = "multi_image"
    input_volume_path: str = ""
    source_image_path: str = ""
    reference_image_path: str = ""
    prompt_template: str = ""
    size: str = "1024x1024"
    quality: str = "low"
    image_model: str = ""  # empty = the app's configured default
    output_format: str = "png"
    background: str = "opaque"
    style_guideline_id: int | None = None
    variations: list[VariationItem] = []


class BatchRunOut(BaseModel):
    batch_id: str
    batch_name: str | None = None
    batch_mode: str = "multi_image"
    input_volume_path: str
    source_image_path: str | None = None
    reference_image_path: str | None = None
    prompt_template: str | None = None
    size: str | None = None
    quality: str | None = None
    image_model: str | None = None
    output_format: str | None = None
    background: str | None = None
    style_guideline_id: int | None = None
    status: str
    created_at: datetime | None = None
    created_by: str | None = None
    job_run_id: int | None = None
    total_images: int | None = None
    successful_images: int | None = None
    output_volume_path: str | None = None
    folder: str = "default"
    # The signed-in user who made the run; None for legacy runs (made before ownership existed).
    owner_email: str | None = None
    # How many of the run's images are published to Shared (set by the batch list).
    shared_images: int = 0


class GeneratedImageOut(BaseModel):
    id: int | None = None
    batch_id: str
    image_name: str | None = None
    prompt: str | None = None
    status: str | None = None
    error_message: str | None = None
    volume_path: str | None = None
    variation_label: str | None = None
    input_image_path: str | None = None
    version_count: int = 0
    description: str | None = None
    tags: list[str] = []
    folder: str | None = None
    thumbnail_path: str | None = None
    # Eval fields populated by ImageAnalyzer (structured output).
    evaluation: str | None = None
    metrics: dict | None = None
    missing_elements: list[str] = []
    safety_flags: list[str] = []
    brand_conflicts: list[str] = []
    improved_prompt: str | None = None
    criteria_evaluation: str | None = None
    # Model that produced the image (NULL for rows created before it was recorded).
    image_model: str | None = None
    # How the image was made and which brand kit it was scored against, so the UI can say what
    # the verdict checked. brand_kit_name is NULL when there was no kit or it was deleted since.
    batch_mode: str | None = None
    brand_kit_id: int | None = None
    brand_kit_name: str | None = None
    # Per-user galleries: the owner (None = legacy, owner unknown) and the Shared folder the image
    # is published to (None = private to its owner).
    owner_email: str | None = None
    shared_folder: str | None = None
    published_at: datetime | None = None
    published_by: str | None = None


class ImageVersionOut(BaseModel):
    version_id: int
    batch_id: str
    image_id: int
    version: int
    prompt: str
    status: str | None = None
    error_message: str | None = None
    volume_path: str | None = None
    created_at: datetime | None = None


class RegenerateRequest(BaseModel):
    prompt: str
    use_source: bool = False


class RegenerateResponse(BaseModel):
    image: GeneratedImageOut
    version: ImageVersionOut


class SearchResultItem(BaseModel):
    batch_id: str
    image_id: int
    image_name: str | None = None
    prompt: str | None = None
    volume_path: str | None = None
    variation_label: str | None = None
    batch_name: str | None = None
    batch_mode: str | None = None
    description: str | None = None
    tags: list[str] = []
    thumbnail_path: str | None = None
    owner_email: str | None = None
    shared_folder: str | None = None
    score: float


class SearchResponse(BaseModel):
    results: list[SearchResultItem]
    query: str


class BatchDetailOut(BaseModel):
    batch: BatchRunOut
    images: list[GeneratedImageOut]



class FolderOut(BaseModel):
    id: UUID
    name: str
    image_count: int = 0
    created_at: datetime | None = None
    # True for a Shared folder (visible to everyone); False for one of the caller's own folders.
    shared: bool = False
    created_by: str | None = None


class FolderCreate(BaseModel):
    name: str
    shared: bool = False


class PublishRequest(BaseModel):
    folder: str  # Shared folder to publish to; created if it doesn't exist


class AssignOwnerRequest(BaseModel):
    email: str


class MeOut(BaseModel):
    email: str
    is_admin: bool


# --- Style guidelines / brand kits (named analyzer criteria + brand assets) ---

class StyleGuidelineOut(BaseModel):
    id: int
    name: str
    body: str
    is_default: bool
    # Brand-kit assets: logo is a UC Volume path ("" = none), palette is hex colours.
    logo_path: str = ""
    palette: list[str] = []
    typography: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None


class StyleGuidelineCreate(BaseModel):
    name: str
    body: str = ""
    is_default: bool = False
    palette: list[str] = []
    typography: str = ""


class StyleGuidelineUpdate(BaseModel):
    name: str | None = None
    body: str | None = None
    is_default: bool | None = None
    palette: list[str] | None = None
    typography: str | None = None


# --- Eval criteria (the fixed 5-cell image-eval metric grid) ---

class EvalCriterionOut(BaseModel):
    key: str
    label: str
    instructions: str
    is_custom: bool
    enabled: bool


class EvalCriterionUpdate(BaseModel):
    instructions: str | None = None
    label: str | None = None   # custom criterion only
    enabled: bool | None = None


# --- Settings models ---

class ImageModelOut(BaseModel):
    id: str
    label: str
    description: str
    qualities: list[str]
    sizes: list[str] | None = None  # None = flexible WxH (see _image_validation.validate_size)
    supports_transparent: bool
    supports_complexity: bool
    supports_svg: bool


class FormatPresetOut(BaseModel):
    """A marketing format for Compose / Adapt (image_gen.FORMAT_PRESETS)."""
    key: str
    label: str
    ratio: str
    size: str


class SettingsOut(BaseModel):
    model_name: str
    image_model: str
    default_quality: str
    default_resolution: str
    default_input_fidelity: str
    default_output_format: str
    vision_volume: str


class SettingsUpdate(BaseModel):
    model_name: str | None = None
    image_model: str | None = None
    default_quality: str | None = None
    default_resolution: str | None = None
    default_input_fidelity: str | None = None
    default_output_format: str | None = None
    vision_volume: str | None = None


# --- Volume browser models ---

class CatalogOut(BaseModel):
    name: str
    comment: str | None = None


class SchemaOut(BaseModel):
    name: str
    comment: str | None = None


class VolumeOut(BaseModel):
    name: str
    full_name: str
    volume_type: str | None = None


class FileEntryOut(BaseModel):
    name: str
    path: str
    is_directory: bool
    file_size: int | None = None


# --- App config ---

class HealthOut(BaseModel):
    status: str  # "ok" when every configured dependency answered; "degraded" otherwise
    version: str
    db: bool  # Lakebase pool answered SELECT 1 (False when no pool is configured)
    eval_enabled: bool  # MLflow ImageEvaluator initialised at startup


class AppConfigOut(BaseModel):
    workspace_url: str
    org_id: str = ""
