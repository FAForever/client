import QtQuick
import QtQuick3D

// the map's colour decals at full resolution, see terrain_decal.frag
CustomMaterial {
    id: material

    required property QtObject layers

    shadingMode: CustomMaterial.Unshaded
    cullMode: Material.NoCulling
    sourceBlend: CustomMaterial.SrcAlpha
    destinationBlend: CustomMaterial.OneMinusSrcAlpha
    vertexShader: "terrain_decal.vert"
    fragmentShader: "terrain_decal.frag"

    property TextureInput atlas: TextureInput {
        texture: Texture {
            textureData: material.layers.decalAtlas
            tilingModeHorizontal: Texture.ClampToEdge
            tilingModeVertical: Texture.ClampToEdge
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput normals: TextureInput {
        texture: Texture {
            textureData: material.layers.normals
            tilingModeHorizontal: Texture.ClampToEdge
            tilingModeVertical: Texture.ClampToEdge
        }
    }
    property TextureInput ramp: TextureInput {
        texture: Texture {
            textureData: material.layers.ramp
            tilingModeHorizontal: Texture.ClampToEdge
            tilingModeVertical: Texture.ClampToEdge
        }
    }

    property vector2d mapSize: layers.mapSize
    property real hasWater: layers.hasWater ? 1 : 0
    property vector3d surfaceColor: layers.surfaceColor
    property vector2d colorLerp: layers.colorLerp
    property vector3d skyColor: layers.skyColor
    property real skyAmount: layers.skyAmount
    property real lightingMultiplier: layers.lightingMultiplier
    property vector3d sunDirection: layers.sunDirection
    property vector3d sunColor: layers.sunColor
    property vector3d sunAmbience: layers.sunAmbience
    property vector3d shadowColor: layers.shadowColor
}
