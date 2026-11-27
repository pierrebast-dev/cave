/**
 * Sigma node program for the Cave graph look (docs/STEP4-SPEC.md §3):
 * a filled disc with a pixel-width ring. The ring colour carries the confidence,
 * the selection (thick white) or the cluster colour (collapsed cluster node);
 * `dashed: 1` draws the ring in 12 dashes (speculative).
 *
 * Node display attributes read here: `color` (fill), `borderColor`, `borderSize`
 * (screen pixels) and `dashed` (0/1). Built from Sigma's own NodeCircleProgram.
 */
import { NodeProgram } from "sigma/rendering";
import type { ProgramInfo } from "sigma/rendering";
import type { NodeDisplayData, RenderParams } from "sigma/types";
import { floatColor } from "sigma/utils";

import { NODE_BORDER, NODE_BORDER_WIDTH, NODE_FILL } from "./graphTheme";

// WebGL enums as literals: the module must import cleanly where WebGL is absent (tests).
const GL_FLOAT = 5126;
const GL_UNSIGNED_BYTE = 5121;
const GL_TRIANGLES = 4;

// language=GLSL
const VERTEX_SHADER_SOURCE = /* glsl */ `
attribute vec4 a_id;
attribute vec4 a_color;
attribute vec4 a_borderColor;
attribute vec2 a_position;
attribute float a_size;
attribute float a_borderSize;
attribute float a_dashed;
attribute float a_angle;

uniform mat3 u_matrix;
uniform float u_sizeRatio;
uniform float u_correctionRatio;

varying vec4 v_color;
varying vec4 v_borderColor;
varying vec2 v_diffVector;
varying float v_radius;
varying float v_borderSize;
varying float v_dashed;

const float bias = 255.0 / 254.0;

void main() {
  float size = a_size * u_correctionRatio / u_sizeRatio * 4.0;
  vec2 diffVector = size * vec2(cos(a_angle), sin(a_angle));
  vec2 position = a_position + diffVector;
  gl_Position = vec4((u_matrix * vec3(position, 1)).xy, 0, 1);

  v_diffVector = diffVector;
  v_radius = size / 2.0;
  // One screen pixel is u_correctionRatio * 2 in this space (see Sigma's circle program).
  v_borderSize = a_borderSize * u_correctionRatio * 2.0;
  v_dashed = a_dashed;

  #ifdef PICKING_MODE
  v_color = a_id;
  v_borderColor = a_id;
  #else
  v_color = a_color;
  v_borderColor = a_borderColor;
  #endif

  v_color.a *= bias;
  v_borderColor.a *= bias;
}
`;

// language=GLSL
const FRAGMENT_SHADER_SOURCE = /* glsl */ `
precision highp float;

varying vec4 v_color;
varying vec4 v_borderColor;
varying vec2 v_diffVector;
varying float v_radius;
varying float v_borderSize;
varying float v_dashed;

uniform float u_correctionRatio;

const float PI = 3.14159265;
const vec4 transparent = vec4(0.0, 0.0, 0.0, 0.0);

void main(void) {
  float aa = u_correctionRatio * 2.0;
  float dist = length(v_diffVector);

  #ifdef PICKING_MODE
  if (dist > v_radius)
    gl_FragColor = transparent;
  else
    gl_FragColor = v_color;
  #else
  vec4 color = v_color;
  if (v_borderSize > 0.0) {
    float inner = v_radius - v_borderSize;
    float ringT = smoothstep(inner - aa * 0.5, inner + aa * 0.5, dist);
    vec4 ring = v_borderColor;
    if (v_dashed > 0.5) {
      float angle = atan(v_diffVector.y, v_diffVector.x);
      float seg = fract((angle + PI) / (2.0 * PI) * 12.0);
      if (seg > 0.55) ring = v_color;
    }
    color = mix(color, ring, ringT);
  }
  float outT = smoothstep(v_radius - aa, v_radius, dist);
  float alpha = color.a * (1.0 - outT);
  gl_FragColor = vec4(color.rgb * alpha, alpha);
  #endif
}
`;

const UNIFORMS = ["u_sizeRatio", "u_correctionRatio", "u_matrix"] as const;

export interface NodeDiscDisplayData extends NodeDisplayData {
  borderColor?: string;
  borderSize?: number;
  dashed?: number;
}

export class NodeDiscProgram extends NodeProgram<(typeof UNIFORMS)[number]> {
  static readonly ANGLE_1 = 0;
  static readonly ANGLE_2 = (2 * Math.PI) / 3;
  static readonly ANGLE_3 = (4 * Math.PI) / 3;

  getDefinition() {
    return {
      VERTICES: 3,
      VERTEX_SHADER_SOURCE,
      FRAGMENT_SHADER_SOURCE,
      METHOD: GL_TRIANGLES,
      UNIFORMS,
      ATTRIBUTES: [
        { name: "a_position", size: 2, type: GL_FLOAT },
        { name: "a_size", size: 1, type: GL_FLOAT },
        { name: "a_color", size: 4, type: GL_UNSIGNED_BYTE, normalized: true },
        { name: "a_borderColor", size: 4, type: GL_UNSIGNED_BYTE, normalized: true },
        { name: "a_borderSize", size: 1, type: GL_FLOAT },
        { name: "a_dashed", size: 1, type: GL_FLOAT },
        { name: "a_id", size: 4, type: GL_UNSIGNED_BYTE, normalized: true },
      ],
      CONSTANT_ATTRIBUTES: [{ name: "a_angle", size: 1, type: GL_FLOAT }],
      CONSTANT_DATA: [[NodeDiscProgram.ANGLE_1], [NodeDiscProgram.ANGLE_2], [NodeDiscProgram.ANGLE_3]],
    };
  }

  processVisibleItem(nodeIndex: number, startIndex: number, data: NodeDiscDisplayData) {
    const array = this.array;
    let i = startIndex;
    array[i++] = data.x;
    array[i++] = data.y;
    array[i++] = data.size;
    array[i++] = floatColor(data.color || NODE_FILL);
    array[i++] = floatColor(data.borderColor || NODE_BORDER);
    array[i++] = data.borderSize ?? NODE_BORDER_WIDTH;
    array[i++] = data.dashed ?? 0;
    array[i] = nodeIndex;
  }

  setUniforms(params: RenderParams, { gl, uniformLocations }: ProgramInfo) {
    const { u_sizeRatio, u_correctionRatio, u_matrix } = uniformLocations;
    gl.uniform1f(u_correctionRatio, params.correctionRatio);
    gl.uniform1f(u_sizeRatio, params.sizeRatio);
    gl.uniformMatrix3fv(u_matrix, false, params.matrix);
  }
}
