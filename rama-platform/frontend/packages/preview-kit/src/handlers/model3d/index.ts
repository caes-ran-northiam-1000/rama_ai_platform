import type { PreviewHandler } from "../../types/handler";

export const model3dHandler: PreviewHandler = {
  id: "model3d",
  label: "3D model",
  category: "model3d",
  extensions: ["glb", "gltf", "obj"],
  mimeTypes: ["model/gltf-binary", "model/gltf+json", "model/obj"],
  priority: 30,
  load: () => import("./ModelViewer"),
};
