# ruff: noqa: E501
"""落雪 Stage post shader 的纯像素语义。

本模块不维护 GPU 状态，只把 DOF、FXAA3、MLAA 与 Color2 的逐像素合同暴露成
可独立测试的数值函数；真实 GL 执行仍由统一 semantic runtime 注入。
"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .stage_post_plan import MlaaArea


def _f32(value: Any) -> float:
    return float(np.float32(value))


def _value(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return min(high, max(low, value))


@dataclass(frozen=True, slots=True)
class PostImage:
    width: int
    height: int
    data: np.ndarray

    @classmethod
    def create(
        cls,
        width: int,
        height: int,
        *,
        channels: int = 4,
        fill: float = 0.0,
    ) -> "PostImage":
        return cls(
            width,
            height,
            np.full((height, width, channels), fill, dtype=np.float32),
        )

    @classmethod
    def from_rows(
        cls,
        width: int,
        height: int,
        data: Any,
        *,
        channels: int = 4,
    ) -> "PostImage":
        array = np.asarray(data, dtype=np.float32)
        if array.ndim == 1:
            array = array.reshape(height, width, channels)
        elif array.ndim == 3 and array.shape[2] < channels:
            padded = np.ones(
                (height, width, channels),
                dtype=np.float32,
            )
            padded[:, :, : array.shape[2]] = array
            array = padded
        return cls(width, height, array.copy())

    def pixel(self, x: int, y: int) -> tuple[float, ...]:
        row = self.data[
            min(max(y, 0), self.height - 1),
            min(max(x, 0), self.width - 1),
        ]
        return tuple(float(value) for value in row)


def sample_image(
    image: PostImage,
    u: float,
    v: float,
    *,
    linear: bool,
) -> tuple[float, float, float, float]:
    """按 shader ``sampleImage`` 的上翻约定采样顶部原点图像。"""
    if not linear:
        x = math.floor(u * image.width)
        y = math.floor(v * image.height)
        values = image.pixel(x, y)
        return (
            float(values[0]),
            float(values[1]),
            float(values[2]),
            float(values[3]),
        )
    fx = u * image.width - 0.5
    fy = v * image.height - 0.5
    x0 = math.floor(fx)
    y0 = math.floor(fy)
    tx = fx - x0
    ty = fy - y0
    a = image.pixel(x0, y0)
    b = image.pixel(x0 + 1, y0)
    c = image.pixel(x0, y0 + 1)
    d = image.pixel(x0 + 1, y0 + 1)
    return (
        float(
            (a[0] * (1.0 - tx) + b[0] * tx) * (1.0 - ty)
            + (c[0] * (1.0 - tx) + d[0] * tx) * ty
        ),
        float(
            (a[1] * (1.0 - tx) + b[1] * tx) * (1.0 - ty)
            + (c[1] * (1.0 - tx) + d[1] * tx) * ty
        ),
        float(
            (a[2] * (1.0 - tx) + b[2] * tx) * (1.0 - ty)
            + (c[2] * (1.0 - tx) + d[2] * tx) * ty
        ),
        float(
            (a[3] * (1.0 - tx) + b[3] * tx) * (1.0 - ty)
            + (c[3] * (1.0 - tx) + d[3] * tx) * ty
        ),
    )


def _at_pixel(
    image: PostImage,
    x: int,
    y: int,
    out_width: int,
    out_height: int,
    *,
    linear: bool,
) -> tuple[float, float, float, float]:
    return sample_image(
        image,
        (x + 0.5) / out_width,
        (y + 0.5) / out_height,
        linear=linear,
    )


# ---------------------------------------------------------------------------
# Depth of field


DOF_COPY_SHADER = """void main(){outputColor=sampleImage(texture0,pixelUv());}"""
DOF_SMALL_SHADER = """void main(){outputColor=sampleImage(texture0,pixelUv());}"""
DOF_NEAR_SHADER = """void main(){
  vec2 tc=pixelUv();
  vec4 small=sampleImage(texture0,tc);
  vec4 blurred=sampleImage(texture1,tc);
  outputColor=vec4(small.rgb,2.0*max(blurred.a,small.a)-small.a);
}"""
DOF_DOWN_SHADER = """uniform vec2 systemParam;
float sceneDistance(vec2 at){
  float depth=sampleImage(texture1,at).r;
  return systemParam.y/(depth+systemParam.x);
}
void main(){
  vec2 tc=pixelUv();
  vec3 color=sampleImage(texture0,tc).rgb;
  float depth=sceneDistance(tc);
  vec2 coc=min(max(shaderParam0.xz*depth+shaderParam0.yw,0.0),1.0);
  outputColor=vec4(color,max(coc.x,coc.y));
}"""
DOF_DEPTH_SHADER = """uniform sampler2D depthImage;
uniform vec2 depthTexelSize;
float linearDofDepth(vec2 at){
  vec2 pixel=at/depthTexelSize-0.5;
  vec2 base=floor(pixel);
  vec2 weight=pixel-base;
  float a=sampleImageLevel0(depthImage,(base+vec2(0.5,0.5))*depthTexelSize).r;
  float b=sampleImageLevel0(depthImage,(base+vec2(1.5,0.5))*depthTexelSize).r;
  float c=sampleImageLevel0(depthImage,(base+vec2(0.5,1.5))*depthTexelSize).r;
  float d=sampleImageLevel0(depthImage,(base+vec2(1.5,1.5))*depthTexelSize).r;
  float top=a+(b-a)*weight.x;
  float bottom=c+(d-c)*weight.x;
  return top+(bottom-top)*weight.y;
}"""
DOF_COMBINE_SHADER = """uniform vec2 systemParam;
uniform vec4 farAndSky;
void main(){
  vec2 tc=pixelUv();
  vec4 med=sampleImage(texture1,tc);
  vec3 large=sampleImage(texture2,tc).rgb;
  float rawDepth=linearDofDepth(tc);
  float depth=systemParam.y/(rawDepth+systemParam.x);
  float coc=0.0;
  if(depth<=farAndSky.w) coc=max(med.a,min(max(farAndSky.x*depth+farAndSky.y,0.0),1.0));
  vec4 weights=min(max(coc*vec4(3.33333325,-2.0,-1.25,1.25)+vec4(1.0,0.39999998,1.25,-0.24999998),0.0),1.0);
  vec3 blurred=weights.z*med.rgb+weights.w*large;
  outputColor=vec4(sampleImage(texture0,tc).rgb*(1.0-coc)+blurred*coc,1.0);
}"""

NO_BLUR_COC = _f32(0.1)
_DOF_GAUSSIAN_WEIGHTS = (
    0.199471,
    0.176033,
    0.120985,
    0.064759,
    0.026995,
    0.008764,
)


def dof_gaussian_shader(focus_no_blur: bool) -> str:
    conditional = focus_no_blur
    taps = "\n".join(
        _dof_gaussian_tap_source(index, weight, conditional)
        for index, weight in enumerate(_DOF_GAUSSIAN_WEIGHTS[1:])
    )
    return f"""uniform vec2 direction;
uniform float noBlurCoc;
void main(){{
  vec2 tc=pixelUv();
  vec4 result=sampleImage(texture0,tc)*0.199471;
  float total=0.199471;
  {taps}
  result.{"rgb" if conditional else "rgba"}/=total;
  outputColor=result;
}}"""


def _dof_gaussian_tap_source(
    index: int,
    weight: float,
    conditional: bool,
) -> str:
    offset = index + 1
    wa = weight
    wb = weight
    optional = (
        f"if(a{index}.a<noBlurCoc) wa{index}=0.0;\n"
        f"  if(b{index}.a<noBlurCoc) wb{index}=0.0;"
        if conditional
        else ""
    )
    return (
        f"vec4 a{index}=sampleImage(texture0,tc+textureSize0.zw*direction*{offset}.0);\n"
        f"  vec4 b{index}=sampleImage(texture0,tc-textureSize0.zw*direction*{offset}.0);\n"
        f"  float wa{index}={wa};\n"
        f"  float wb{index}={wb};\n"
        f"  {optional}\n"
        f"  result.{'rgb' if conditional else 'rgba'}"
        f"+=a{index}.{'rgb' if conditional else 'rgba'}*wa{index}"
        f"+b{index}.{'rgb' if conditional else 'rgba'}*wb{index};\n"
        f"  total+=wa{index}+wb{index};"
    )


def dof_linear_depth(
    depth: PostImage,
    x: int,
    y: int,
    out_width: int,
    out_height: int,
) -> float:
    return _at_pixel(
        depth,
        x,
        y,
        out_width,
        out_height,
        linear=True,
    )[0]


def dof_copy_pixel(
    source: PostImage,
    x: int,
    y: int,
    out_width: int | None = None,
    out_height: int | None = None,
) -> tuple[float, float, float, float]:
    return _at_pixel(
        source,
        x,
        y,
        source.width if out_width is None else out_width,
        source.height if out_height is None else out_height,
        linear=True,
    )


def dof_down_pixel(
    color: PostImage,
    depth: PostImage,
    x: int,
    y: int,
    near_and_far: Sequence[float],
    system_param: Sequence[float],
) -> tuple[float, float, float, float]:
    sampled = _at_pixel(
        color,
        x,
        y,
        color.width,
        color.height,
        linear=True,
    )
    depth_value = _at_pixel(
        depth,
        x,
        y,
        depth.width,
        depth.height,
        linear=False,
    )[0]
    distance = system_param[1] / (depth_value + system_param[0])
    near_coc = _clamp(near_and_far[0] * distance + near_and_far[1])
    far_coc = _clamp(near_and_far[2] * distance + near_and_far[3])
    return sampled[0], sampled[1], sampled[2], max(near_coc, far_coc)


def dof_gaussian_pixel(
    source: PostImage,
    x: int,
    y: int,
    direction: Sequence[float],
    *,
    focus_no_blur: bool,
    no_blur_coc: float = NO_BLUR_COC,
) -> tuple[float, float, float, float]:
    center = sample_image(
        source,
        (x + 0.5) / source.width,
        (y + 0.5) / source.height,
        linear=True,
    )
    result = [center[index] * _DOF_GAUSSIAN_WEIGHTS[0] for index in range(4)]
    total = _DOF_GAUSSIAN_WEIGHTS[0]
    for tap in range(1, 6):
        weight = _DOF_GAUSSIAN_WEIGHTS[tap]
        for sign in (-1.0, 1.0):
            sample = sample_image(
                source,
                (x + 0.5 + sign * direction[0] * tap) / source.width,
                (y + 0.5 + sign * direction[1] * tap) / source.height,
                linear=True,
            )
            if focus_no_blur and sample[3] < no_blur_coc:
                continue
            channels = 3 if focus_no_blur else 4
            for channel in range(channels):
                result[channel] += sample[channel] * weight
            total += weight
    channels = 3 if focus_no_blur else 4
    for channel in range(channels):
        result[channel] /= total
    return result[0], result[1], result[2], result[3]


def dof_near_pixel(
    small: PostImage,
    blurred: PostImage,
    x: int,
    y: int,
) -> tuple[float, float, float, float]:
    first = _at_pixel(
        small,
        x,
        y,
        small.width,
        small.height,
        linear=True,
    )
    second = _at_pixel(
        blurred,
        x,
        y,
        blurred.width,
        blurred.height,
        linear=True,
    )
    return (
        first[0],
        first[1],
        first[2],
        2.0 * max(second[3], first[3]) - first[3],
    )


def dof_small_pixel(
    source: PostImage,
    x: int,
    y: int,
) -> tuple[float, float, float, float]:
    return _at_pixel(
        source,
        x,
        y,
        source.width,
        source.height,
        linear=True,
    )


def dof_combine_pixel(
    scene: PostImage,
    medium: PostImage,
    large: PostImage,
    depth: PostImage,
    x: int,
    y: int,
    system_param: Sequence[float],
    far_and_sky: Sequence[float],
) -> tuple[float, float, float, float]:
    original = _at_pixel(
        scene,
        x,
        y,
        scene.width,
        scene.height,
        linear=True,
    )
    med = _at_pixel(
        medium,
        x,
        y,
        medium.width,
        medium.height,
        linear=True,
    )
    big = _at_pixel(
        large,
        x,
        y,
        large.width,
        large.height,
        linear=True,
    )
    raw_depth = dof_linear_depth(depth, x, y, depth.width, depth.height)
    distance = system_param[1] / (raw_depth + system_param[0])
    coc = 0.0
    if distance <= far_and_sky[3]:
        coc = max(
            med[3],
            _clamp(far_and_sky[0] * distance + far_and_sky[1]),
        )
    weights = [
        _clamp(coc * factor + bias)
        for factor, bias in zip(
            (3.33333325, -2.0, -1.25, 1.25),
            (1.0, 0.39999998, 1.25, -0.24999998),
            strict=True,
        )
    ]
    blurred = [weights[2] * med[index] + weights[3] * big[index] for index in range(3)]
    return (
        original[0] * (1.0 - coc) + blurred[0] * coc,
        original[1] * (1.0 - coc) + blurred[1] * coc,
        original[2] * (1.0 - coc) + blurred[2] * coc,
        1.0,
    )


# ---------------------------------------------------------------------------
# FXAA3


FXAA3_SHADER = """void main(){
  vec2 center=pixelUv();
  vec2 rcpFrame=textureSize0.zw;
  vec2 shifted=center-rcpFrame*(0.5-0.25);
  vec3 luma=vec3(0.299,0.587,0.114);
  vec3 rgbNW=sampleImage(texture0,shifted).xyz;
  vec3 rgbNE=sampleImage(texture0,shifted+vec2(1.0,0.0)*rcpFrame).xyz;
  vec3 rgbSW=sampleImage(texture0,shifted+vec2(0.0,1.0)*rcpFrame).xyz;
  vec3 rgbSE=sampleImage(texture0,shifted+vec2(1.0,1.0)*rcpFrame).xyz;
  vec4 base=sampleImage(texture0,center);
  vec3 rgbM=base.xyz;
  float lumaNW=dot(rgbNW,luma);
  float lumaNE=dot(rgbNE,luma);
  float lumaSW=dot(rgbSW,luma);
  float lumaSE=dot(rgbSE,luma);
  float lumaM=dot(rgbM,luma);
  float lumaMin=min(lumaM,min(min(lumaNW,lumaNE),min(lumaSW,lumaSE)));
  float lumaMax=max(lumaM,max(max(lumaNW,lumaNE),max(lumaSW,lumaSE)));
  vec2 dir;
  dir.x=-((lumaNW+lumaNE)-(lumaSW+lumaSE));
  dir.y=((lumaNW+lumaSW)-(lumaNE+lumaSE));
  float dirReduce=max((lumaNW+lumaNE+lumaSW+lumaSE)*(0.25*(1.0/8.0)),1.0/128.0);
  float rcpDirMin=1.0/(min(abs(dir.x),abs(dir.y))+dirReduce);
  dir=min(vec2(8.0,8.0),max(vec2(-8.0,-8.0),dir*rcpDirMin))*rcpFrame;
  vec3 rgbA=(1.0/2.0)*(
    sampleImage(texture0,center+dir*(1.0/3.0-0.5)).xyz+
    sampleImage(texture0,center+dir*(2.0/3.0-0.5)).xyz);
  vec3 rgbB=rgbA*(1.0/2.0)+(1.0/4.0)*(
    sampleImage(texture0,center+dir*(0.0/3.0-0.5)).xyz+
    sampleImage(texture0,center+dir*(3.0/3.0-0.5)).xyz);
  float lumaB=dot(rgbB,luma);
  if((lumaB<lumaMin)||(lumaB>lumaMax)){
    outputColor=vec4(rgbA,base.w);
    return;
  }
  outputColor=vec4(rgbB,base.w);
}"""


def _luma_fxaa(color: Sequence[float]) -> float:
    return 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]


def fxaa3_pixel(
    scene: PostImage,
    x: int,
    y: int,
) -> tuple[float, float, float, float]:
    width = scene.width
    height = scene.height
    u = (x + 0.5) / width
    v = (y + 0.5) / height
    rx = 1.0 / width
    ry = 1.0 / height
    shifted_u = u - rx * 0.25
    shifted_v = v - ry * 0.25
    nw = sample_image(scene, shifted_u, shifted_v, linear=True)
    ne = sample_image(scene, shifted_u + rx, shifted_v, linear=True)
    sw = sample_image(scene, shifted_u, shifted_v + ry, linear=True)
    se = sample_image(scene, shifted_u + rx, shifted_v + ry, linear=True)
    base = sample_image(scene, u, v, linear=True)
    lnw = _luma_fxaa(nw)
    lne = _luma_fxaa(ne)
    lsw = _luma_fxaa(sw)
    lse = _luma_fxaa(se)
    luma_min = min(_luma_fxaa(base), lnw, lne, lsw, lse)
    luma_max = max(_luma_fxaa(base), lnw, lne, lsw, lse)
    dx = -(lnw + lne - (lsw + lse))
    dy = lnw + lsw - (lne + lse)
    reduce = max((lnw + lne + lsw + lse) * (0.25 / 8.0), 1.0 / 128.0)
    reciprocal = 1.0 / (min(abs(dx), abs(dy)) + reduce)
    dx = min(8.0, max(-8.0, dx * reciprocal)) * rx
    dy = min(8.0, max(-8.0, dy * reciprocal)) * ry

    def tap(offset: float) -> tuple[float, float, float, float]:
        return sample_image(
            scene,
            u + dx * (offset - 0.5),
            v + dy * (offset - 0.5),
            linear=True,
        )

    first = tap(1.0 / 3.0)
    second = tap(2.0 / 3.0)
    rgb_a = [0.5 * (first[index] + second[index]) for index in range(3)]
    low = tap(0.0)
    high = tap(1.0)
    rgb_b = [
        rgb_a[index] * 0.5 + 0.25 * (low[index] + high[index]) for index in range(3)
    ]
    luma_b = _luma_fxaa(rgb_b)
    rgb = rgb_a if luma_b < luma_min or luma_b > luma_max else rgb_b
    return rgb[0], rgb[1], rgb[2], base[3]


def fxaa3_image(scene: PostImage) -> PostImage:
    output = PostImage.create(scene.width, scene.height)
    for y in range(scene.height):
        for x in range(scene.width):
            output.data[y, x] = fxaa3_pixel(scene, x, y)
    return output


# ---------------------------------------------------------------------------
# MLAA


MLAA_EDGE_SHADER = """void main(){
  vec2 tc=pixelUv();
  vec4 offset0=tc.xyxy+textureSize0.zwzw*vec4(-1.0,0.0,0.0,-1.0);
  vec4 offset1=tc.xyxy+textureSize0.zwzw*vec4(1.0,0.0,0.0,1.0);
  vec3 weights=vec3(0.2126,0.7152,0.0722);
  float L=dot(sampleImage(texture0,tc).rgb,weights);
  float Lleft=dot(sampleImage(texture0,offset0.xy).rgb,weights);
  float Ltop=dot(sampleImage(texture0,offset0.zw).rgb,weights);
  float Lright=dot(sampleImage(texture0,offset1.xy).rgb,weights);
  float Lbottom=dot(sampleImage(texture0,offset1.zw).rgb,weights);
  vec4 delta=abs(vec4(L)-vec4(Lleft,Ltop,Lright,Lbottom));
  outputColor=step(vec4(shaderParam0.x),delta);
}"""


def mlaa_weight_shader(distance: int) -> str:
    return f"""const float MAX_DISTANCE={distance}.0;
const float MAX_SEARCH_STEPS=8.0;
vec4 edgeAt(vec2 tc,vec2 offset){{return sampleImageLevel0(texture1,tc+textureSize0.zw*offset);}}
float searchXLeft(vec2 tc){{
  float i;
  float e=0.0;
  for(i=-1.5;i>-2.0*MAX_SEARCH_STEPS;i-=2.0){{
    e=edgeAt(tc,vec2(i,0.0)).g;
    if(e<0.9)return max(i+1.5-2.0*e,-2.0*MAX_SEARCH_STEPS);
  }}
  return max(i+1.5-2.0*e,-2.0*MAX_SEARCH_STEPS);
}}
float searchXRight(vec2 tc){{
  float i;
  float e=0.0;
  for(i=1.5;i<2.0*MAX_SEARCH_STEPS;i+=2.0){{
    e=edgeAt(tc,vec2(i,0.0)).g;
    if(e<0.9)return min(i-1.5+2.0*e,2.0*MAX_SEARCH_STEPS);
  }}
  return min(i-1.5+2.0*e,2.0*MAX_SEARCH_STEPS);
}}
float searchYUp(vec2 tc){{
  float i;
  float e=0.0;
  for(i=-1.5;i>-2.0*MAX_SEARCH_STEPS;i-=2.0){{
    e=edgeAt(tc,vec2(0.0,i)).r;
    if(e<0.9)return max(i+1.5-2.0*e,-2.0*MAX_SEARCH_STEPS);
  }}
  return max(i+1.5-2.0*e,-2.0*MAX_SEARCH_STEPS);
}}
float searchYDown(vec2 tc){{
  float i;
  float e=0.0;
  for(i=1.5;i<2.0*MAX_SEARCH_STEPS;i+=2.0){{
    e=edgeAt(tc,vec2(0.0,i)).r;
    if(e<0.9)return min(i-1.5+2.0*e,2.0*MAX_SEARCH_STEPS);
  }}
  return min(i-1.5+2.0*e,2.0*MAX_SEARCH_STEPS);
}}
vec2 areaLookup(vec2 dist,float e1,float e2){{
  float areaSize=MAX_DISTANCE*5.0;
  vec2 pixcoord=MAX_DISTANCE*floor(4.0*vec2(e1,e2)+0.5)+dist;
  vec2 areaUv=pixcoord/(areaSize-1.0);
  return textureLod(texture2,areaUv,0.0).rg;
}}
void main(){{
  vec2 tc=pixelUv();
  vec4 areas=vec4(0.0);
  vec2 e=sampleImage(texture0,tc).rg;
  if(e.g!=0.0){{
    vec2 d=vec2(searchXLeft(tc),searchXRight(tc));
    vec4 coords=vec4(d.x,-0.25,d.y+1.0,-0.25)*textureSize0.zwzw+tc.xyxy;
    float e1=sampleImageLevel0(texture1,coords.xy).r;
    float e2=sampleImageLevel0(texture1,coords.zw).r;
    areas.rg=areaLookup(abs(d),e1,e2);
  }}
  if(e.r!=0.0){{
    vec2 d=vec2(searchYUp(tc),searchYDown(tc));
    vec4 coords=vec4(-0.25,d.x,-0.25,d.y+1.0)*textureSize0.zwzw+tc.xyxy;
    float e1=sampleImageLevel0(texture1,coords.xy).g;
    float e2=sampleImageLevel0(texture1,coords.zw).g;
    areas.ba=areaLookup(abs(d),e1,e2);
  }}
  outputColor=areas;
}}"""


MLAA_BLEND_SHADER = """void main(){
  vec2 tc=pixelUv();
  vec4 offset1=tc.xyxy+textureSize0.zwzw*vec4(1.0,0.0,0.0,1.0);
  vec4 topLeft=sampleImage(texture2,tc);
  float bottom=sampleImage(texture2,offset1.zw).g;
  float right=sampleImage(texture2,offset1.xy).a;
  vec4 a=vec4(topLeft.r,bottom,topLeft.b,right);
  vec4 w=a*a*a;
  float sum=dot(w,vec4(1.0));
  if(sum<1e-5){
    outputColor=sampleImage(texture1,tc);
    return;
  }
  vec4 color=vec4(0.0);
  vec4 coords=vec4(0.0,-a.r,0.0,a.g)*textureSize0.wwww+tc.xyxy;
  color=sampleImage(texture1,coords.xy)*w.r+color;
  color=sampleImage(texture1,coords.zw)*w.g+color;
  coords=vec4(-a.b,0.0,a.a,0.0)*textureSize0.zzzz+tc.xyxy;
  color=sampleImage(texture1,coords.xy)*w.b+color;
  color=sampleImage(texture1,coords.zw)*w.a+color;
  outputColor=color/sum;
}"""


def _mlaa_luma(scene: PostImage, x: int, y: int) -> float:
    value = scene.pixel(x, y)
    return 0.2126 * value[0] + 0.7152 * value[1] + 0.0722 * value[2]


def mlaa_edges(
    scene: PostImage,
    threshold: float,
) -> PostImage:
    output = PostImage.create(scene.width, scene.height)
    for y in range(scene.height):
        for x in range(scene.width):
            luma = _mlaa_luma(scene, x, y)
            around = (
                _mlaa_luma(scene, x - 1, y),
                _mlaa_luma(scene, x, y - 1),
                _mlaa_luma(scene, x + 1, y),
                _mlaa_luma(scene, x, y + 1),
            )
            output.data[y, x] = [
                1.0 if abs(luma - value) >= threshold else 0.0 for value in around
            ]
    return output


def _mlaa_area_at(
    area: PostImage,
    distance: int,
    dx: float,
    dy: float,
    first_edge: float,
    second_edge: float,
) -> tuple[float, float]:
    # 与上游 shader 的 areaLookup 保持同一整数常量；查表自身尺寸比分母多 5。
    area_size = distance * 5
    px = distance * math.floor(4.0 * first_edge + 0.5) + dx
    py = distance * math.floor(4.0 * second_edge + 0.5) + dy
    sampled = sample_image(
        area,
        px / (area_size - 1.0),
        py / (area_size - 1.0),
        linear=False,
    )
    return sampled[0], sampled[1]


def mlaa_weights(
    edges: PostImage,
    area: PostImage,
    distance: int,
) -> PostImage:
    output = PostImage.create(edges.width, edges.height)
    max_steps = 8

    def search(
        u: float,
        v: float,
        start: float,
        step: float,
        horizontal: bool,
    ) -> float:
        index = start
        value = 0.0
        channel = 1 if horizontal else 0
        condition = (
            (lambda at: at > -2 * max_steps)
            if step < 0
            else (lambda at: at < 2 * max_steps)
        )
        while condition(index):
            sampled = sample_image(
                edges,
                u + index / edges.width if horizontal else u,
                v if horizontal else v + index / edges.height,
                linear=True,
            )
            value = sampled[channel]
            if value < 0.9:
                return (
                    max(index + 1.5 - 2.0 * value, -2.0 * max_steps)
                    if step < 0
                    else min(index - 1.5 + 2.0 * value, 2.0 * max_steps)
                )
            index += step
        return (
            max(index + 1.5 - 2.0 * value, -2.0 * max_steps)
            if step < 0
            else min(index - 1.5 + 2.0 * value, 2.0 * max_steps)
        )

    for y in range(edges.height):
        for x in range(edges.width):
            u = (x + 0.5) / edges.width
            v = (y + 0.5) / edges.height
            er, eg = edges.pixel(x, y)[:2]
            result = [0.0, 0.0, 0.0, 0.0]
            if eg:
                left = search(u, v, -1.5, -2.0, True)
                right = search(u, v, 1.5, 2.0, True)
                e1 = sample_image(
                    edges,
                    u + left / edges.width,
                    v - 0.25 / edges.height,
                    linear=True,
                )[0]
                e2 = sample_image(
                    edges,
                    u + (right + 1.0) / edges.width,
                    v - 0.25 / edges.height,
                    linear=True,
                )[0]
                result[0], result[1] = _mlaa_area_at(
                    area,
                    distance,
                    abs(left),
                    abs(right),
                    e1,
                    e2,
                )
            if er:
                up = search(u, v, -1.5, -2.0, False)
                down = search(u, v, 1.5, 2.0, False)
                e1 = sample_image(
                    edges,
                    u - 0.25 / edges.width,
                    v + up / edges.height,
                    linear=True,
                )[1]
                e2 = sample_image(
                    edges,
                    u - 0.25 / edges.width,
                    v + (down + 1.0) / edges.height,
                    linear=True,
                )[1]
                result[2], result[3] = _mlaa_area_at(
                    area,
                    distance,
                    abs(up),
                    abs(down),
                    e1,
                    e2,
                )
            output.data[y, x] = result
    return output


def mlaa_blend(scene: PostImage, weights: PostImage) -> PostImage:
    output = PostImage.create(scene.width, scene.height)
    for y in range(scene.height):
        for x in range(scene.width):
            u = (x + 0.5) / scene.width
            v = (y + 0.5) / scene.height
            top_left = weights.pixel(x, y)
            bottom = weights.pixel(x, y + 1)[1]
            right = weights.pixel(x + 1, y)[3]
            areas = (top_left[0], bottom, top_left[2], right)
            cube = tuple(value * value * value for value in areas)
            total = sum(cube)
            base = sample_image(scene, u, v, linear=True)
            if total < 1e-5:
                output.data[y, x] = base
                continue
            taps = (
                sample_image(
                    scene,
                    u,
                    v - areas[0] / scene.height,
                    linear=True,
                ),
                sample_image(
                    scene,
                    u,
                    v + areas[1] / scene.height,
                    linear=True,
                ),
                sample_image(
                    scene,
                    u - areas[2] / scene.width,
                    v,
                    linear=True,
                ),
                sample_image(
                    scene,
                    u + areas[3] / scene.width,
                    v,
                    linear=True,
                ),
            )
            output.data[y, x] = [
                sum(taps[index][channel] * cube[index] for index in range(4)) / total
                for channel in range(4)
            ]
    return output


def mlaa_area_image(area: MlaaArea) -> PostImage:
    values = np.frombuffer(area.texels, dtype=np.uint8).astype(np.float32)
    rgba = np.ones((area.size, area.size, 4), dtype=np.float32)
    rgba[:, :, 0] = values[0::2].reshape(area.size, area.size) / 255.0
    rgba[:, :, 1] = values[1::2].reshape(area.size, area.size) / 255.0
    return PostImage(area.size, area.size, rgba)


# ---------------------------------------------------------------------------
# Stage Color2


COLOR2_FRAGMENT = """#version 300 es
precision highp float;
uniform sampler2D sourceImage;
uniform vec4 colorSaturation;
uniform bool applyCurve;
uniform vec4 brightnessContrastGammaPower;
in vec2 uv;
out vec4 outputColor;
void main(){
  vec4 base=texture(sourceImage,uv);
  if(!applyCurve){outputColor=base;return;}
  base=max(base,vec4(0.0));
  base.rgb=pow(base.rgb+1.0,vec3(brightnessContrastGammaPower.w))-1.0;
  base.rgb=pow(base.rgb,vec3(brightnessContrastGammaPower.z))+brightnessContrastGammaPower.x;
  base.rgb=max(vec3(0.0),base.rgb*brightnessContrastGammaPower.y+0.5);
  vec3 mono=dot(base.rgb,vec3(0.299,0.587,0.114))*colorSaturation.rgb;
  base.rgb=mix(mono,base.rgb,colorSaturation.a);
  outputColor=base;
}"""


def color2_pixel(
    color: Sequence[float],
    saturation: Sequence[float],
    curve: Sequence[float],
) -> tuple[float, float, float, float]:
    base = [max(float(value), 0.0) for value in color[:4]]
    base[0] = (base[0] + 1.0) ** curve[3] - 1.0
    base[1] = (base[1] + 1.0) ** curve[3] - 1.0
    base[2] = (base[2] + 1.0) ** curve[3] - 1.0
    for channel in range(3):
        base[channel] = base[channel] ** curve[2] + curve[0]
        base[channel] = max(
            0.0,
            base[channel] * curve[1] + 0.5,
        )
    mono = 0.299 * base[0] + 0.587 * base[1] + 0.114 * base[2]
    base[0] = mono * saturation[0] * (1.0 - saturation[3]) + base[0] * saturation[3]
    base[1] = mono * saturation[1] * (1.0 - saturation[3]) + base[1] * saturation[3]
    base[2] = mono * saturation[2] * (1.0 - saturation[3]) + base[2] * saturation[3]
    return base[0], base[1], base[2], base[3]


__all__ = [
    "COLOR2_FRAGMENT",
    "DOF_COMBINE_SHADER",
    "DOF_COPY_SHADER",
    "DOF_DEPTH_SHADER",
    "DOF_DOWN_SHADER",
    "DOF_NEAR_SHADER",
    "DOF_SMALL_SHADER",
    "FXAA3_SHADER",
    "MLAA_BLEND_SHADER",
    "MLAA_EDGE_SHADER",
    "NO_BLUR_COC",
    "PostImage",
    "color2_pixel",
    "dof_combine_pixel",
    "dof_copy_pixel",
    "dof_down_pixel",
    "dof_gaussian_pixel",
    "dof_gaussian_shader",
    "dof_linear_depth",
    "dof_near_pixel",
    "dof_small_pixel",
    "fxaa3_image",
    "fxaa3_pixel",
    "mlaa_area_image",
    "mlaa_blend",
    "mlaa_edges",
    "mlaa_weight_shader",
    "mlaa_weights",
    "sample_image",
]
