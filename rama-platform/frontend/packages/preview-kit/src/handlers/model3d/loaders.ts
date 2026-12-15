import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OBJLoader } from "three/examples/jsm/loaders/OBJLoader.js";

export type ModelFormat = "glb" | "gltf" | "obj";

/**
 * Parses a model from bytes. GLB and self-contained GLTF load directly.
 * GLTF files that reference external buffers or textures fail, because only the
 * single file is available to the loader.
 */
export function loadModel(bytes: ArrayBuffer, format: ModelFormat): Promise<THREE.Object3D> {
  if (format === "obj") {
    return Promise.resolve(new OBJLoader().parse(new TextDecoder("utf-8").decode(bytes)));
  }
  return new Promise((resolve, reject) => {
    new GLTFLoader().parse(
      bytes,
      "",
      (gltf) => resolve(gltf.scene),
      (error) =>
        reject(new Error(error instanceof Error ? error.message : "Couldn't read this 3D model.")),
    );
  });
}

/** Frees geometry, materials, and textures held by a model's meshes. */
export function disposeObject(root: THREE.Object3D): void {
  root.traverse((object) => {
    if (!(object instanceof THREE.Mesh)) return;
    object.geometry.dispose();
    const materials = Array.isArray(object.material) ? object.material : [object.material];
    for (const material of materials) {
      for (const value of Object.values(material)) {
        if (value instanceof THREE.Texture) value.dispose();
      }
      material.dispose();
    }
  });
}
