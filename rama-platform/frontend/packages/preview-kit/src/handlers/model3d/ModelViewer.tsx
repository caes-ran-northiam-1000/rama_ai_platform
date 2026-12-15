import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { ViewerProps } from "../../types/handler";
import type { ResolvedTheme } from "../../core/theme/ThemeProvider";
import { extensionOf } from "../../detect";
import { toError } from "../../utils/assert";
import { sourceBlob, sourceName } from "../../utils/source";
import shared from "../shared/viewer.module.css";
import styles from "./ModelViewer.module.css";
import { disposeObject, loadModel, type ModelFormat } from "./loaders";

const MAX_BYTES = 150 * 1024 * 1024;
const BACKGROUND: Record<ResolvedTheme, number> = { light: 0xf7f7f8, dark: 0x1c1c20 };

interface SceneHandle {
  scene: THREE.Scene;
  controls: OrbitControls;
  getModel: () => THREE.Object3D | null;
  resetView: () => void;
}

interface Stats {
  meshes: number;
  triangles: number;
}

export default function ModelViewer({ source, theme, onError, onReady }: ViewerProps) {
  const name = sourceName(source);
  const mountRef = useRef<HTMLDivElement>(null);
  const handleRef = useRef<SceneHandle | null>(null);
  const [status, setStatus] = useState<"loading" | "ready">("loading");
  const [wireframe, setWireframe] = useState(false);
  const [autoRotate, setAutoRotate] = useState(() => !prefersReducedMotion());
  const [stats, setStats] = useState<Stats | null>(null);

  // Scene lifecycle: build the renderer, load the model, and dispose everything on change or unmount.
  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;

    const renderer = createRenderer();
    if (!renderer) {
      onError(new Error("WebGL isn't available in this browser."));
      return;
    }

    let cancelled = false;
    let frame = 0;
    let model: THREE.Object3D | null = null;
    setStatus("loading");
    setStats(null);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(BACKGROUND[theme]);
    scene.add(new THREE.HemisphereLight(0xffffff, 0x444444, 1.2));
    const key = new THREE.DirectionalLight(0xffffff, 1.5);
    key.position.set(1, 2, 3);
    scene.add(key);

    const camera = new THREE.PerspectiveCamera(45, 1, 0.01, 10_000);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    mount.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;

    const resize = () => {
      const width = Math.max(1, mount.clientWidth);
      const height = Math.max(1, mount.clientHeight);
      // false leaves the canvas's CSS size to the stylesheet
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(mount);
    resize();

    handleRef.current = {
      scene,
      controls,
      getModel: () => model,
      resetView: () => {
        if (model) frameModel(model, camera, controls);
      },
    };

    const tick = () => {
      frame = requestAnimationFrame(tick);
      controls.update();
      renderer.render(scene, camera);
    };
    tick();

    (async () => {
      try {
        const bytes = await sourceBlob(source).arrayBuffer();
        if (bytes.byteLength > MAX_BYTES) {
          throw new Error("This model is larger than 150 MB.");
        }
        const format = modelFormat(name);
        if (!format) throw new Error(`Unsupported model format for ${name}`);

        const loaded = await loadModel(bytes, format);
        if (cancelled) {
          disposeObject(loaded);
          return;
        }
        model = loaded;
        scene.add(loaded);
        frameModel(loaded, camera, controls);
        setStats(countStats(loaded));
        setStatus("ready");
        onReady?.();
      } catch (e) {
        if (!cancelled) onError(toError(e));
      }
    })();

    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
      observer.disconnect();
      controls.dispose();
      if (model) {
        scene.remove(model);
        disposeObject(model);
      }
      renderer.dispose();
      renderer.domElement.remove();
      handleRef.current = null;
    };
  }, [source]);

  // Runs after the scene exists, and again once the model is ready
  useEffect(() => {
    const handle = handleRef.current;
    if (handle) handle.controls.autoRotate = autoRotate;
  }, [autoRotate, status]);

  useEffect(() => {
    const model = handleRef.current?.getModel();
    if (model) applyWireframe(model, wireframe);
  }, [wireframe, status]);

  useEffect(() => {
    const handle = handleRef.current;
    if (handle) handle.scene.background = new THREE.Color(BACKGROUND[theme]);
  }, [theme, status]);

  return (
    <div className={shared.root}>
      <div className={shared.toolbar}>
        <button type="button" className={shared.button} onClick={() => handleRef.current?.resetView()}>
          Reset view
        </button>
        <button
          type="button"
          className={shared.button}
          aria-pressed={wireframe}
          onClick={() => setWireframe((w) => !w)}
        >
          Wireframe
        </button>
        <button
          type="button"
          className={shared.button}
          aria-pressed={autoRotate}
          onClick={() => setAutoRotate((a) => !a)}
        >
          Auto-rotate
        </button>
        <span className={shared.spacer} />
        {stats && (
          <span className={shared.muted}>
            {stats.meshes.toLocaleString()} meshes · {stats.triangles.toLocaleString()} triangles
          </span>
        )}
      </div>

      {status === "loading" && <p className={shared.notice}>Loading model…</p>}

      <div ref={mountRef} className={styles.canvas} role="img" aria-label={`3D model: ${name}`} />
    </div>
  );
}

function createRenderer(): THREE.WebGLRenderer | null {
  try {
    return new THREE.WebGLRenderer({ antialias: true, alpha: true });
  } catch {
    return null;
  }
}

function modelFormat(name: string): ModelFormat | null {
  const ext = extensionOf(name);
  return ext === "glb" || ext === "gltf" || ext === "obj" ? ext : null;
}

/** Moves the camera so the whole model fits in view and orbits around its center. */
function frameModel(model: THREE.Object3D, camera: THREE.PerspectiveCamera, controls: OrbitControls) {
  const box = new THREE.Box3().setFromObject(model);
  if (box.isEmpty()) return;

  const center = box.getCenter(new THREE.Vector3());
  const size = box.getSize(new THREE.Vector3());
  const radius = Math.max(size.x, size.y, size.z) / 2 || 1;
  const distance = radius / Math.sin((camera.fov * Math.PI) / 360);

  camera.near = radius / 100;
  camera.far = distance * 100;
  camera.updateProjectionMatrix();

  controls.target.copy(center);
  camera.position.copy(center).add(new THREE.Vector3(0, radius * 0.5, distance * 1.2));
  camera.lookAt(center);
  controls.update();
}

function applyWireframe(root: THREE.Object3D, on: boolean) {
  root.traverse((object) => {
    if (!(object instanceof THREE.Mesh)) return;
    const materials = Array.isArray(object.material) ? object.material : [object.material];
    for (const material of materials) {
      (material as THREE.Material & { wireframe?: boolean }).wireframe = on;
    }
  });
}

function countStats(root: THREE.Object3D): Stats {
  let meshes = 0;
  let triangles = 0;
  root.traverse((object) => {
    if (!(object instanceof THREE.Mesh)) return;
    meshes++;
    const geometry = object.geometry;
    const vertexCount = geometry.index ? geometry.index.count : (geometry.attributes.position?.count ?? 0);
    triangles += Math.floor(vertexCount / 3);
  });
  return { meshes, triangles };
}

function prefersReducedMotion(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;
}
