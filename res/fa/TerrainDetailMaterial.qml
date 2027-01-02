import QtQuick
import QtQuick3D

// blends the map's strata at full resolution, like the game, see terrain_detail.frag
CustomMaterial {
    id: material

    required property QtObject layers

    shadingMode: CustomMaterial.Unshaded
    cullMode: Material.NoCulling
    vertexShader: "terrain_detail.vert"
    fragmentShader: "terrain_detail.frag"

    property TextureInput stratum0: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[0]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput stratum1: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[1]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput stratum2: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[2]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput stratum3: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[3]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput stratum4: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[4]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput stratum5: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[5]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput stratum6: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[6]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput stratum7: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[7]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput stratum8: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[8]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput stratum9: TextureInput {
        texture: Texture {
            textureData: material.layers.strata[9]
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property real scale0: layers.scales[0]
    property real scale1: layers.scales[1]
    property real scale2: layers.scales[2]
    property real scale3: layers.scales[3]
    property real scale4: layers.scales[4]
    property real scale5: layers.scales[5]
    property real scale6: layers.scales[6]
    property real scale7: layers.scales[7]
    property real scale8: layers.scales[8]
    property real scale9: layers.scales[9]

    property TextureInput mask0: TextureInput {
        texture: Texture {
            textureData: material.layers.masks[0]
            tilingModeHorizontal: Texture.ClampToEdge
            tilingModeVertical: Texture.ClampToEdge
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput mask1: TextureInput {
        texture: Texture {
            textureData: material.layers.masks[1]
            tilingModeHorizontal: Texture.ClampToEdge
            tilingModeVertical: Texture.ClampToEdge
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput normalX: TextureInput {
        texture: Texture {
            textureData: material.layers.normalX
            tilingModeHorizontal: Texture.ClampToEdge
            tilingModeVertical: Texture.ClampToEdge
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput normalZ: TextureInput {
        texture: Texture {
            textureData: material.layers.normalZ
            tilingModeHorizontal: Texture.ClampToEdge
            tilingModeVertical: Texture.ClampToEdge
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property TextureInput ramp: TextureInput {
        texture: Texture {
            textureData: material.layers.ramp
            tilingModeHorizontal: Texture.ClampToEdge
            tilingModeVertical: Texture.ClampToEdge
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }

    property vector2d mapSize: layers.mapSize
    property real hasWater: layers.hasWater ? 1 : 0
    property vector2d waterLevels: layers.waterLevels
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
