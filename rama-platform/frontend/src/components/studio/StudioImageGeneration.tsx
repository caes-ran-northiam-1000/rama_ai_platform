import { useEffect, useMemo, useState } from "react";
import { api } from "../../lib/api/client";
import styles from "./StudioImageGeneration.module.css";

type ModelOption = Awaited<ReturnType<typeof api.models.options>>[number];
interface GeneratedImage {
  dataUrl: string;
  index: number;
  saved: boolean;
  operation: "image-edit" | "image-generation";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function readImages(response: Record<string, unknown>): string[] {
  if (!Array.isArray(response.data)) return [];
  return response.data.flatMap((item) => {
    if (!isRecord(item) || typeof item.b64_json !== "string") return [];
    const mime = typeof item.mime_type === "string" && item.mime_type.startsWith("image/")
      ? item.mime_type
      : "image/png";
    return [`data:${mime};base64,${item.b64_json}`];
  });
}

export default function StudioImageGeneration() {
  const [profiles, setProfiles] = useState<ModelOption[]>([]);
  const [profilesError, setProfilesError] = useState<string | null>(null);
  const [profileId, setProfileId] = useState("");
  const [prompt, setPrompt] = useState("");
  const [reference, setReference] = useState<File | null>(null);
  const [referenceUrl, setReferenceUrl] = useState<string | null>(null);
  const [images, setImages] = useState<GeneratedImage[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("");

  useEffect(() => {
    let active = true;
    void api.models.options().then((items) => {
      if (!active) return;
      setProfiles(items);
      const capable = items.find((item) => item.loaded
        && (item.backend === "openai" || item.backend === "gemini"));
      setProfileId(capable?.profile_id ?? "");
    }).catch((cause: unknown) => {
      if (active) setProfilesError(cause instanceof Error ? cause.message : "Model capabilities could not be loaded.");
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!reference) {
      setReferenceUrl(null);
      return;
    }
    const url = URL.createObjectURL(reference);
    setReferenceUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [reference]);

  const capableProfiles = useMemo(
    () => profiles.filter((item) => item.loaded && (item.backend === "openai" || item.backend === "gemini")),
    [profiles],
  );
  const selected = capableProfiles.find((item) => item.profile_id === profileId) ?? null;
  const editSupported = selected?.backend === "openai";

  const run = async (edit: boolean) => {
    if (!selected || !prompt.trim() || busy) return;
    if (edit && (!reference || !editSupported)) return;
    setBusy(true);
    setError(null);
    setStatus(edit ? "Editing with OpenAI image editing…" : `Generating with ${selected.backend}…`);
    try {
      const body = { prompt: prompt.trim(), profile_id: selected.profile_id, model: "gpt-image-1" };
      const response = edit
        ? await api.chat.mediaEditImage(reference!, body)
        : await api.chat.mediaGenerateImage({ ...body, size: "1024x1024", n: 1 });
      const generated = readImages(response);
      if (!generated.length) throw new Error("The selected provider returned no downloadable image data.");
      setImages(generated.map((dataUrl, index) => ({
        dataUrl,
        index,
        saved: false,
        operation: edit ? "image-edit" : "image-generation",
      })));
      setStatus(`Created ${generated.length} image${generated.length === 1 ? "" : "s"} with ${selected.backend}.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Image generation failed.");
      setStatus("");
    } finally {
      setBusy(false);
    }
  };

  const save = async (image: GeneratedImage) => {
    if (!selected) return;
    setError(null);
    try {
      await api.artifacts.create(
        `Generated image ${image.index + 1}`,
        "image",
        image.dataUrl,
        {
          provenance: {
            operation: image.operation,
            prompt,
            provider: selected.backend,
            profile_model: selected.model,
            image_model: "gpt-image-1",
            profile_id: selected.profile_id,
            source_image: image.operation === "image-edit" ? reference?.name ?? null : null,
            saved_at: new Date().toISOString(),
          },
        },
      );
      setImages((current) => current.map((item) =>
        item.index === image.index ? { ...item, saved: true } : item));
      setStatus("Image saved to Files with provider and prompt provenance.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The image could not be saved.");
    }
  };

  return (
    <section className={styles.root} aria-label="Image creation and editing">
      <h2>Image creation and editing</h2>
      <p className={styles.note}>
        Uses a loaded image-capable provider only. Image editing is offered only for OpenAI profiles;
        unsupported providers are not silently substituted.
      </p>
      {profilesError && <p className={styles.error} role="alert">{profilesError}</p>}
      {capableProfiles.length > 0 ? (
        <label className={styles.field}>
          <span>Provider profile</span>
          <select value={profileId} onChange={(event) => setProfileId(event.target.value)} disabled={busy}>
            {capableProfiles.map((option) => (
              <option key={option.profile_id} value={option.profile_id}>
                {option.name} - {option.backend} - {option.model}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <p className={styles.note} role="status">
          No loaded OpenAI or Gemini profile is available. Load one in Models to enable image creation.
        </p>
      )}
      {selected && (
        <p className={styles.route} role="status">
          Provider: {selected.backend}. Loaded profile: {selected.name} ({selected.model}).
          Image model: gpt-image-1{selected.backend === "gemini" ? " (mapped to Gemini Nano Banana 3)" : ""}.
          {editSupported ? " Image generation and editing are available." : " Generation is available; editing is not supported by this provider."}
        </p>
      )}
      <label className={styles.field}>
        <span>Prompt</span>
        <textarea value={prompt} onChange={(event) => setPrompt(event.target.value)}
          maxLength={20000} rows={3} placeholder="Describe the image or the edit…" />
      </label>
      <label className={styles.field}>
        <span>Reference image (optional; required for editing)</span>
        <input type="file" accept="image/png,image/jpeg,image/webp"
          onChange={(event) => setReference(event.target.files?.[0] ?? null)} />
      </label>
      <div className={styles.actions}>
        <button type="button" className="btn" disabled={!selected || !prompt.trim() || busy}
          onClick={() => void run(false)}>{busy && status.startsWith("Generating") ? "Generating…" : "Generate image"}</button>
        <button type="button" className="btn" disabled={!selected || !editSupported || !reference || !prompt.trim() || busy}
          onClick={() => void run(true)}>{busy && status.startsWith("Editing") ? "Editing…" : "Edit reference image"}</button>
      </div>
      {status && <p className={styles.note} role="status">{status}</p>}
      {error && <p className={styles.error} role="alert">{error}</p>}
      {images.length > 0 && (
        <div className={styles.results} aria-label="Generated image results">
          {images[0]?.operation === "image-edit" && referenceUrl
            && <figure><img src={referenceUrl} alt="Reference image before editing" /><figcaption>Before</figcaption></figure>}
          {images.map((image) => (
            <figure key={image.index}>
              <img src={image.dataUrl} alt={`Generated image ${image.index + 1}`} />
              <figcaption>{image.operation === "image-edit" ? "After" : `Result ${image.index + 1}`}</figcaption>
              <div className={styles.actions}>
                <a className="btn" href={image.dataUrl} download={`rama-image-${image.index + 1}.png`}>Download</a>
                <button type="button" className="btn" disabled={image.saved} onClick={() => void save(image)}>
                  {image.saved ? "Saved to Files" : "Save to Files"}
                </button>
              </div>
            </figure>
          ))}
        </div>
      )}
    </section>
  );
}
