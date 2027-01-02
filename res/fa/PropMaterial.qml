import QtQuick
import QtQuick3D

CustomMaterial {
    id: material

    required property QtObject layer
    required property var entry
    property real heightScale: 1

    shadingMode: CustomMaterial.Unshaded
    cullMode: Material.NoCulling
    sourceBlend: entry.blend ? CustomMaterial.One : CustomMaterial.NoBlend
    destinationBlend: entry.blend ? CustomMaterial.OneMinusSrcAlpha : CustomMaterial.NoBlend
    vertexShader: "prop.vert"
    fragmentShader: "prop.frag"

    property TextureInput albedo: TextureInput {
        texture: Texture {
            textureData: material.entry.albedo
            generateMipmaps: true
            mipFilter: Texture.Linear
        }
    }
    property real alphaRef: entry.alphaRef
    property real blended: entry.blend ? 1 : 0
    property real lightingMultiplier: layer.lightingMultiplier
    property vector3d sunDirection: layer.sunDirection
    property vector3d sunColor: layer.sunColor
    property vector3d sunAmbience: layer.sunAmbience
    property vector3d shadowColor: layer.shadowColor
}
