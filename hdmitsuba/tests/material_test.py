# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Tests for the hdMitsuba render delegate Materials."""

from __future__ import annotations

import numpy as np
from pxr import Gf
from pxr import Plug
from pxr import Sdf
from pxr import Usd
from pxr import UsdGeom
from pxr import UsdLux
from pxr import UsdShade
import pytest

from hdmitsuba.tests import test_helpers
import usd_render


@pytest.mark.parametrize(
    'scene_name',
    [
        'materials',
        'checkerboard',
        'clearcoat',
        'normalmap',
        'nodegraphs',
        'display_color',
        'display_color_fallback',
        'mitsuba_bitmap',
        'opacity',
        'texture_fallback_unauthored',
        'uv_texture',
        'uv_texture_scale_bias',
        'volumes',
        'materialx',
        'materialx_bump',
        'materialx_displacement',
        'materialx_flake',
        'materialx_furnace',
        'materialx_lobes',
    ],
)
def test_render(scene_name: str):
  stage = Usd.Stage.Open(
      f'{test_helpers.TEST_ASSETS_PATH}/materials/{scene_name}.usda'
  )
  camera_path = '/root/Camera/Camera'
  test_helpers.create_render_settings(stage)

  test_helpers.assert_hydra_equal_to_offline(
      stage, camera_path, f'test_render_{scene_name}', atol=0.05
  )


@pytest.mark.parametrize(
    'scene_name, textures',
    [
        ('materials', ['albedo.png']),
        ('uv_texture', ['uv_quadrants.png', 'albedo.png']),
        ('materialx', ['albedo.png', 'normalmap.png']),
    ],
)
def test_render_usdz(tmp_path, scene_name: str, textures: list[str]):
  stage = Usd.Stage.Open(
      f'{test_helpers.TEST_ASSETS_PATH}/materials/{scene_name}.usda'
  )
  test_helpers.create_render_settings(stage)
  usda_path = str(tmp_path / f'{scene_name}.usda')
  stage.GetRootLayer().Export(usda_path)
  usdz_path = str(tmp_path / f'{scene_name}.usdz')
  with Sdf.ZipFileWriter.CreateNew(usdz_path) as writer:
    writer.AddFile(usda_path, f'{scene_name}.usda')
    for tex in textures:
      writer.AddFile(
          f'{test_helpers.TEST_ASSETS_PATH}/materials/textures/{tex}',
          f'textures/{tex}',
      )
  test_helpers.assert_hydra_equal_to_offline(
      Usd.Stage.Open(usdz_path),
      '/root/Camera/Camera',
      f'test_render_usdz_{scene_name}',
      atol=0.05,
  )


@pytest.mark.parametrize(
    ('scene_name', 'output_prefix', 'dominant_channel'),
    [
        ('texture_fallback', 'test_fallback_texture', 1),
        ('texture_fallback_corrupt', 'test_fallback_texture_corrupt', 2),
    ],
)
def test_texture_fallback(
    scene_name: str, output_prefix: str, dominant_channel: int
):
  stage = Usd.Stage.Open(
      f'{test_helpers.TEST_ASSETS_PATH}/materials/{scene_name}.usda'
  )
  test_helpers.create_render_settings(stage)

  image_hd, image_usd = test_helpers.assert_hydra_equal_to_offline(
      stage, '/root/Camera/Camera', output_prefix, spp=8, atol=0.05
  )
  other_channels = [c for c in range(3) if c != dominant_channel]
  for image in (image_hd, image_usd):
    center_pixel = image[70, 100, :3]
    for other in other_channels:
      assert center_pixel[dominant_channel] > center_pixel[other]


def test_modify_material():
  stage = test_helpers.open_test_stage('materials/materials.usda')

  camera_path = '/root/Camera/Camera'
  test_helpers.create_render_settings(stage)

  engine = usd_render.RenderEngine(stage)
  engine.configure(
      hydra_delegate_id='HdMitsubaRendererPlugin',
      camera_path=camera_path,
  )

  image_original = engine.render()['color']

  # Modify the Material by disconnecting the texture of the diffuse ground.
  # "ModifyMaterial" step
  shader = UsdShade.Shader.Get(stage, '/root/_materials/ground/Principled_BSDF')
  assert shader is not None
  diffuse_color = shader.GetInput('diffuseColor')
  assert diffuse_color is not None
  diffuse_color.ClearSources()
  diffuse_color.Set(Gf.Vec3f(0.0, 0.0, 1.0))

  image_modified = engine.render()['color']
  test_helpers.write_image(image_original, 'test_modify_material_original.png')
  test_helpers.write_image(image_modified, 'test_modify_material_modified.png')

  assert np.mean(np.abs(image_modified - image_original)) > 0.02

  # "ResetMaterial" step
  # Reset the Material to its original state by removing the session override.
  diffuse_color.GetAttr().Clear()
  image_reset = engine.render()['color']
  test_helpers.robust_assert_close(image_reset, image_original, atol=0.05)


@pytest.mark.parametrize('render_context', ['', 'glslfx'])
def test_unsupported_diffuse_falls_back_to_display_color(render_context: str):
  stage = test_helpers.open_test_stage('materials/display_color.usda')
  cube = stage.GetPrimAtPath('/root/Cube/Cube')
  cube.GetAttribute('primvars:displayColor').Set([(0.1, 0.9, 0.15)])
  mat = UsdShade.Material.Define(stage, '/root/_materials/PtexMat')
  surf = UsdShade.Shader.Define(stage, '/root/_materials/PtexMat/Preview')
  surf.CreateIdAttr('UsdPreviewSurface')
  diffuse = surf.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f)
  diffuse.Set(Gf.Vec3f(0.15, 0.2, 0.9))
  mat.CreateSurfaceOutput(render_context).ConnectToSource(
      surf.ConnectableAPI(), 'surface'
  )
  UsdShade.MaterialBindingAPI.Apply(cube).Bind(mat)
  test_helpers.create_render_settings(stage, resolution=(64, 64), spp=16)
  engine = usd_render.RenderEngine(stage)
  engine.configure(
      hydra_delegate_id='HdMitsubaRendererPlugin',
      camera_path='/root/Camera/Camera',
  )
  img_blue, _ = test_helpers.assert_hydra_equal_to_offline(
      stage,
      '/root/Camera/Camera',
      'test_ptex_fallback_before',
      engine=engine,
      spp=16,
      atol=0.05,
  )
  r, g, b = img_blue[32, 32, :3]
  assert b > 2.0 * max(r, g)

  # Connecting an unsupported (Ptex) texture reveals the green displayColor.
  ptex = UsdShade.Shader.Define(stage, '/root/_materials/PtexMat/Ptex')
  ptex.CreateIdAttr('HwPtexTexture_1')
  diffuse.ConnectToSource(ptex.ConnectableAPI(), 'rgb')
  img_green, _ = test_helpers.assert_hydra_equal_to_offline(
      stage,
      '/root/Camera/Camera',
      'test_ptex_fallback_after',
      engine=engine,
      spp=16,
      atol=0.05,
  )
  r, g, b = img_green[32, 32, :3]
  assert g > 2.0 * max(r, b)


def test_unused_texture_not_loaded(capfd):
  stage = test_helpers.open_test_stage('materials/display_color.usda')
  mat = UsdShade.Material.Define(stage, '/root/Mat')
  surf = UsdShade.Shader.Define(stage, '/root/Mat/Surface')
  surf.CreateIdAttr('UsdPreviewSurface')
  mat.CreateSurfaceOutput().ConnectToSource(surf.ConnectableAPI(), 'surface')
  # Neither texture exists: only consumed inputs should attempt a load.
  for name in ('roughness', 'occlusion'):
    tex = UsdShade.Shader.Define(stage, f'/root/Mat/{name}')
    tex.CreateIdAttr('UsdUVTexture')
    tex.CreateInput('file', Sdf.ValueTypeNames.Asset).Set(f'/no_{name}.png')
    surf.CreateInput(name, Sdf.ValueTypeNames.Float).ConnectToSource(
        tex.ConnectableAPI(), 'r'
    )
  UsdShade.MaterialBindingAPI.Apply(
      stage.GetPrimAtPath('/root/Cube/Cube')
  ).Bind(mat)
  test_helpers.create_render_settings(stage, resolution=(16, 16), spp=1)
  engine = usd_render.RenderEngine(stage)
  engine.configure(hydra_delegate_id='HdMitsubaRendererPlugin')
  engine.render()
  err = capfd.readouterr().err
  assert 'no_roughness' in err and 'no_occlusion' not in err


_HAS_HIO_TIFF = any(
    'tif' in td.get('imageTypes', ())
    for p in Plug.Registry().GetAllPlugins()
    for td in p.metadata.get('Types', {}).values()
)


@pytest.mark.parametrize(
    'texture_name',
    [
        pytest.param(
            'uv_quadrants.tif',
            marks=pytest.mark.skipif(
                not _HAS_HIO_TIFF,
                reason='Requires an OpenUSD HioImage plugin with TIFF support.',
            ),
        ),
        'uv_quadrants_v1.tga',
    ],
)
def test_render_hio_texture(texture_name: str) -> None:
  """Verifies HioImage fallback loading across materials and lights."""
  stage = Usd.Stage.Open(
      f'{test_helpers.TEST_ASSETS_PATH}/materials/tiff_texture.usda'
  )
  if texture_name != 'uv_quadrants.tif':
    tex_path = (
        f'{test_helpers.TEST_ASSETS_PATH}/materials/textures/{texture_name}'
    )
    for prim in stage.Traverse():
      for attr in prim.GetAttributes():
        if isinstance(attr.Get(), Sdf.AssetPath):
          attr.Set(Sdf.AssetPath(tex_path))
  test_helpers.create_render_settings(stage)
  img_hd, _ = test_helpers.assert_hydra_equal_to_offline(
      stage, '/root/Camera/Camera', f'test_render_hio_texture_{texture_name}'
  )
  # Check top-left and bottom-left quadrants of the unlit MaterialX tile to
  # ensure the pixels were decoded (not a fallback color).
  np.testing.assert_allclose(
      img_hd[55, 152, :3], np.array([200.0, 40.0, 80.0]) / 255.0, atol=2e-2
  )
  np.testing.assert_allclose(
      img_hd[85, 152, :3], np.array([60.0, 80.0, 220.0]) / 255.0, atol=2e-2
  )


def test_backface_two_sided_shading() -> None:
  """Verifies opaque/masked UsdPreviewSurface and fallback BSDFs shade backfaces."""
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)

  # Camera sits on the -Z side looking at +Z-normal planes (back faces).
  cam = UsdGeom.Camera.Define(stage, '/Camera')
  cam.CreateFocalLengthAttr(35.0)
  cam.CreateHorizontalApertureAttr(36.0)
  cam.CreateVerticalApertureAttr(20.0)
  cam.AddTranslateOp().Set(Gf.Vec3d(0.0, 0.0, -5.0))
  cam.AddRotateYOp().Set(180.0)

  dome = UsdLux.DomeLight.Define(stage, '/Sky')
  dome.CreateIntensityAttr(1.0)
  dome.CreateColorAttr(Gf.Vec3f(1.0, 1.0, 1.0))

  def add_plane(name: str, x: float) -> UsdGeom.Plane:
    plane = UsdGeom.Plane.Define(stage, f'/{name}')
    plane.CreateAxisAttr('Z')
    plane.CreateWidthAttr(0.75)
    plane.CreateLengthAttr(0.75)
    plane.AddTranslateOp().Set(Gf.Vec3d(x, 0.0, 0.0))
    return plane

  def bind_preview(
      plane: UsdGeom.Plane,
      name: str,
      color: tuple[float, float, float],
      *,
      normal_path: str | None = None,
      opacity: float | None = None,
      opacity_threshold: float | None = None,
  ) -> None:
    mat = UsdShade.Material.Define(stage, f'/Mat_{name}')
    surf = UsdShade.Shader.Define(stage, f'/Mat_{name}/Surface')
    surf.CreateIdAttr('UsdPreviewSurface')
    surf.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(
        Gf.Vec3f(*color)
    )
    surf.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(0.8)
    if opacity is not None:
      surf.CreateInput('opacity', Sdf.ValueTypeNames.Float).Set(opacity)
    if opacity_threshold is not None:
      surf.CreateInput('opacityThreshold', Sdf.ValueTypeNames.Float).Set(
          opacity_threshold
      )
    if normal_path is not None:
      ntex = UsdShade.Shader.Define(stage, f'/Mat_{name}/NormalTex')
      ntex.CreateIdAttr('UsdUVTexture')
      ntex.CreateInput('file', Sdf.ValueTypeNames.Asset).Set(normal_path)
      ntex.CreateInput('sourceColorSpace', Sdf.ValueTypeNames.Token).Set('raw')
      ntex.CreateInput('scale', Sdf.ValueTypeNames.Float4).Set(
          Gf.Vec4f(2.0, 2.0, 2.0, 1.0)
      )
      ntex.CreateInput('bias', Sdf.ValueTypeNames.Float4).Set(
          Gf.Vec4f(-1.0, -1.0, -1.0, 0.0)
      )
      surf.CreateInput('normal', Sdf.ValueTypeNames.Normal3f).ConnectToSource(
          ntex.CreateOutput('rgb', Sdf.ValueTypeNames.Float3)
      )
    mat.CreateSurfaceOutput().ConnectToSource(surf.ConnectableAPI(), 'surface')
    UsdShade.MaterialBindingAPI.Apply(plane.GetPrim()).Bind(mat)

  normal_png = (
      f'{test_helpers.TEST_ASSETS_PATH}/materials/textures/normalmap.png'
  )
  bind_preview(
      add_plane('OpaqueNormal', -1.8),
      'OpaqueNormal',
      (0.15, 0.8, 0.15),
      normal_path=normal_png,
  )
  bind_preview(
      add_plane('Masked', -0.9),
      'Masked',
      (0.8, 0.15, 0.15),
      opacity=0.8,
      opacity_threshold=0.5,
  )
  dc_plane = add_plane('DisplayColor', 0.0)
  dc_plane.CreateDisplayColorAttr([Gf.Vec3f(0.15, 0.25, 0.85)])
  add_plane('DefaultBsdf', 0.9)
  bind_preview(
      add_plane('Transmissive', 1.8),
      'Transmissive',
      (0.9, 0.9, 0.9),
      opacity=0.4,
  )

  test_helpers.create_render_settings(stage, resolution=(200, 60), spp=128)
  img_hd, img_usd = test_helpers.assert_hydra_equal_to_offline(
      stage, '/Camera', 'test_backface_two_sided_shading', atol=0.05
  )

  # Sample the center of each plane (left-to-right at row 30).
  # Camera faces +Z with +X to the left (rotateY=180), so x=-1.8 is rightmost.
  for img in (img_hd, img_usd):
    opaque_px = img[30, 168, :3]
    masked_px = img[30, 134, :3]
    dc_px = img[30, 100, :3]
    default_px = img[30, 66, :3]
    assert opaque_px[1] > 0.45 and opaque_px[1] > opaque_px[0] * 2.0
    assert masked_px[0] > 0.45 and masked_px[0] > masked_px[1] * 2.0
    assert dc_px[2] > 0.5 and dc_px[2] > dc_px[0] * 2.0
    assert np.all(default_px > 0.35)
