import {
  parse
} from "./chunk-3EQCCKQI.js";
import "./chunk-FKXJ2EAZ.js";
import "./chunk-EXPZDNDW.js";
import "./chunk-XAPK75OW.js";
import "./chunk-67EGS6AK.js";
import "./chunk-M7OJ5PGM.js";
import "./chunk-K4XBQATW.js";
import "./chunk-FGLDF3Y2.js";
import "./chunk-BTRKTRQF.js";
import "./chunk-GRV3E53T.js";
import "./chunk-75D6UDM4.js";
import "./chunk-XK2DS6VZ.js";
import "./chunk-GV7Y2RC2.js";
import "./chunk-Z5LAUIUU.js";
import "./chunk-MPZITP4J.js";
import "./chunk-74MV3X2D.js";
import "./chunk-NZYN5KXF.js";
import {
  selectSvgElement
} from "./chunk-N5GJQCI5.js";
import {
  configureSvgSize
} from "./chunk-CTJ5BXSM.js";
import {
  log
} from "./chunk-W7TW4QXS.js";
import {
  __name
} from "./chunk-UEB47VSI.js";
import "./chunk-2TUXWMP5.js";

// node_modules/mermaid/dist/chunks/mermaid.core/infoDiagram-KBXO4MBG.mjs
var parser = {
  parse: __name(async (input) => {
    const ast = await parse("info", input);
    log.debug(ast);
  }, "parse")
};
var DEFAULT_INFO_DB = {
  version: "12.3.0" + (true ? "" : "-tiny")
};
var getVersion = __name(() => DEFAULT_INFO_DB.version, "getVersion");
var db = {
  getVersion
};
var draw = __name((text, id, version) => {
  log.debug("rendering info diagram\n" + text);
  const svg = selectSvgElement(id);
  configureSvgSize(svg, 100, 400, true);
  const group = svg.append("g");
  group.append("text").attr("x", 100).attr("y", 40).attr("class", "version").attr("font-size", 32).style("text-anchor", "middle").text(`v${version}`);
}, "draw");
var renderer = { draw };
var diagram = {
  parser,
  db,
  renderer
};
export {
  diagram
};
//# sourceMappingURL=infoDiagram-KBXO4MBG-A6PILYBB.js.map
