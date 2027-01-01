import QtQuick
import QtQuick.Controls.Fusion
import QtQuick3D
import QtQuick3D.Helpers

View3D {
    id: view

    required property Geometry terrainGeometry
    // showAxes, heightScale and the lattice built for that scale
    required property QtObject options
    property QtObject props: null
    property QtObject propModels: null
    readonly property bool propModelsShown: propModels !== null && propModels.ready
    property QtObject detail: null
    readonly property bool gameLighting: detail !== null && detail.gameLighting
    readonly property bool gpuDetail: detail !== null && detail.gpuShown
    required property var wrecks
    // resource and spawn markers
    property var markers: []
    // of the hovered wreck or marker
    property string hoveredText: ""
    required property TextureData terrainTexture
    required property real mapWidth
    required property real mapHeight
    required property bool hasWater
    required property real waterElevation
    required property quaternion lightRotation
    readonly property real heightScale: options.heightScale

    // mapFrom3DScene only works once a frame was rendered
    property int framesRendered: 0

    camera: camera
    environment: SceneEnvironment {
        clearColor: "#1e1e1e"
        backgroundMode: SceneEnvironment.Color
    }

    Node {
        id: cameraOrigin
        objectName: "cameraOrigin"
        position: Qt.vector3d(
            view.mapWidth / 2,
            (view.options.latticeBottom + view.options.latticeTop) / 2 * view.heightScale,
            view.mapHeight / 2)
        eulerRotation.x: -35

        PerspectiveCamera {
            id: camera
            // far enough for the whole lattice to fit the 60 degree field of view
            z: Math.hypot(view.mapWidth, view.mapHeight,
                          (view.options.latticeTop - view.options.latticeBottom) * view.heightScale)
            clipNear: z / 1000
            clipFar: z * 4
        }
    }

    DirectionalLight {
        ambientColor: Qt.rgba(0.15, 0.15, 0.15, 1)
        brightness: 0.6
        rotation: view.lightRotation
    }

    PrincipledMaterial {
        id: plainMaterial
        baseColorMap: terrainMap
        lighting: view.gameLighting ? PrincipledMaterial.NoLighting
                                    : PrincipledMaterial.FragmentLighting
        // the preview already has the game's lighting baked in, keep part of it unlit
        emissiveMap: terrainMap
        emissiveFactor: view.gameLighting ? Qt.vector3d(0, 0, 0) : Qt.vector3d(0.4, 0.4, 0.4)
        roughness: 1
        metalness: 0
        cullMode: Material.NoCulling
    }

    Instantiator {
        id: detailMaterial
        active: view.detail !== null
        delegate: TerrainDetailMaterial {
            layers: view.detail.gpuLayers
        }
    }

    Instantiator {
        id: decalMaterial
        active: view.detail !== null
        delegate: TerrainDecalMaterial {
            layers: view.detail.gpuLayers
        }
    }

    Texture {
        id: terrainMap
        textureData: view.terrainTexture
        generateMipmaps: true
        mipFilter: Texture.Linear
    }

    Node {
        scale: Qt.vector3d(1, view.heightScale, 1)

        Model {
            visible: !view.gpuDetail
            geometry: view.terrainGeometry
            materials: plainMaterial
        }

        Model {
            // every height of the map with the GPU's detail
            visible: view.gpuDetail
            geometry: view.detail !== null ? view.detail.gpuLayers.geometry : null
            materials: detailMaterial.object
        }

        Model {
            visible: view.gpuDetail && view.detail.gpuLayers.hasDecals
            geometry: view.detail !== null ? view.detail.gpuLayers.decalGeometry : null
            materials: decalMaterial.object
        }

        Model {
            // the game's own water color is baked into such textures
            visible: view.hasWater && !view.gameLighting
            source: "#Rectangle"
            position: Qt.vector3d(view.mapWidth / 2, view.waterElevation, view.mapHeight / 2)
            eulerRotation.x: -90
            // the built-in rectangle is 100 by 100
            scale: Qt.vector3d(view.mapWidth / 100, view.mapHeight / 100, 1)
            materials: PrincipledMaterial {
                baseColor: "#3a78b0"
                opacity: 0.3
                roughness: 0.15
                alphaMode: PrincipledMaterial.Blend
            }
        }

        Model {
            visible: view.options.showAxes
            geometry: view.options.latticeGeometry
            materials: PrincipledMaterial {
                lighting: PrincipledMaterial.NoLighting
                baseColor: "#8a8a8a"
            }
        }

        Model {
            id: propMarkers
            visible: view.props !== null && view.options.showProps && !view.props.empty
            geometry: view.props !== null ? view.props.geometry : null
            pickable: true
            materials: PrincipledMaterial {
                lighting: PrincipledMaterial.NoLighting
                vertexColorsEnabled: true
            }
        }
    }

    Repeater3D {
        model: view.propModelsShown ? view.propModels.models : []

        Model {
            required property var modelData

            visible: view.options.showProps
            geometry: modelData.geometry
            instancing: FileInstancing { source: modelData.instances }
            instancingLodMin: modelData.nearest
            instancingLodMax: modelData.farthest
            materials: PropMaterial {
                layer: view.propModels
                entry: modelData
                heightScale: view.heightScale
            }
        }
    }

    FrameAnimation {
        running: view.framesRendered < 2
        onTriggered: view.framesRendered++
    }

    Repeater {
        model: view.options.showAxes ? view.options.latticeLabels : []

        Text {
            required property var modelData
            readonly property vector3d screenPosition: {
                // dependencies of the projection
                camera.scenePosition; camera.sceneRotation; view.width; view.height
                view.framesRendered
                const scenePosition = Qt.vector3d(
                    modelData.x, modelData.y * view.heightScale, modelData.z)
                return view.mapFrom3DScene(scenePosition)
            }
            x: screenPosition.x - width / 2
            y: screenPosition.y - height / 2
            text: modelData.text
            color: "#d0d0d0"
            font.pixelSize: 13
        }
    }

    OrbitCameraController {
        anchors.fill: parent
        origin: cameraOrigin
        camera: camera
        panEnabled: false

        DragHandler {
            target: null
            acceptedButtons: Qt.RightButton | Qt.MiddleButton
            onActiveChanged: view.lastPanPosition = centroid.position
            onCentroidChanged: if (active) view.panTo(centroid.position)
        }

        DragHandler {
            target: null
            acceptedButtons: Qt.LeftButton
            acceptedModifiers: Qt.ControlModifier
            onActiveChanged: view.lastPanPosition = centroid.position
            onCentroidChanged: if (active) view.panTo(centroid.position)
        }
    }

    property point lastPanPosition

    function panTo(position) {
        const dx = position.x - lastPanPosition.x
        const dy = position.y - lastPanPosition.y
        lastPanPosition = position
        const unitsPerPixel = camera.z * 2 * Math.tan(camera.fieldOfView * Math.PI / 360)
            / view.height
        const yaw = cameraOrigin.eulerRotation.y * Math.PI / 180
        const pitch = Math.max(Math.abs(cameraOrigin.eulerRotation.x), 10) * Math.PI / 180
        const right = Qt.vector3d(Math.cos(yaw), 0, -Math.sin(yaw))
        const forward = Qt.vector3d(-Math.sin(yaw), 0, -Math.cos(yaw))
        cameraOrigin.position = cameraOrigin.position
            .minus(right.times(dx * unitsPerPixel))
            .plus(forward.times(dy * unitsPerPixel / Math.sin(pitch)))
    }

    Repeater {
        model: view.markers

        Image {
            required property var modelData
            readonly property vector3d screenPosition: {
                camera.scenePosition; camera.sceneRotation; view.width; view.height
                view.framesRendered
                return view.mapFrom3DScene(Qt.vector3d(
                    modelData.x, modelData.y * view.heightScale, modelData.z))
            }
            visible: screenPosition.z > 0
            x: screenPosition.x - width / 2
            y: screenPosition.y - height / 2
            width: modelData.size
            height: modelData.size
            fillMode: Image.PreserveAspectFit
            smooth: true
            source: modelData.icon

            Text {
                anchors { horizontalCenter: parent.horizontalCenter; top: parent.bottom }
                visible: text !== ""
                text: parent.modelData.label
                color: "white"
                style: Text.Outline
                styleColor: "black"
                font.pixelSize: 12
            }

            HoverHandler {
                onHoveredChanged: {
                    view.hoveredText = hovered ? parent.modelData.text : ""
                    view.updateReadout()
                }
            }
        }
    }

    Repeater {
        model: view.options.showWrecks ? view.wrecks : []

        Image {
            required property var modelData
            readonly property vector3d screenPosition: {
                camera.scenePosition; camera.sceneRotation; view.width; view.height
                view.framesRendered
                return view.mapFrom3DScene(Qt.vector3d(
                    modelData.x, modelData.y * view.heightScale, modelData.z))
            }
            visible: screenPosition.z > 0
            x: screenPosition.x - width / 2
            y: screenPosition.y - height / 2
            width: 24
            height: 24
            source: modelData.icon
            opacity: modelData.optional ? 0.5 : 1

            HoverHandler {
                onHoveredChanged: {
                    view.hoveredText = hovered ? parent.modelData.text : ""
                    view.updateReadout()
                }
            }
        }
    }

    HoverHandler {
        id: hover
        onPointChanged: view.updateReadout()
        onHoveredChanged: view.updateReadout()
    }

    function propAt(x, y, near) {
        if (!view.options.showProps)
            return null
        let found = null
        const result = view.pick(x, y)
        if (result.objectHit === propMarkers) {
            const position = result.scenePosition
            found = {
                distance: result.distance, x: position.x, z: position.z,
                text: view.props.nameAt(position.x, position.z),
            }
        }
        if (view.propModelsShown) {
            const model = view.propModels.propAt(
                near, view.mapTo3DScene(Qt.vector3d(x, y, 100)), view.heightScale)
            if (model && (!found || model.distance < found.distance))
                found = model
        }
        return found
    }

    function updateReadout() {
        if (view.hoveredText !== "") {
            readout.text = view.hoveredText
            return
        }
        if (!hover.hovered) {
            readout.text = ""
            return
        }
        const x = hover.point.position.x, y = hover.point.position.y
        const near = view.mapTo3DScene(Qt.vector3d(x, y, 0))
        const ground = view.options.terrainPoint(near, view.mapTo3DScene(Qt.vector3d(x, y, 100)))
        const prop = propAt(x, y, near)
        const groundDistance = !ground ? Infinity : camera.scenePosition.minus(
            Qt.vector3d(ground.x, ground.y * view.heightScale, ground.z)).length()
        if (prop && prop.distance <= groundDistance) {
            readout.text = `x ${prop.x.toFixed(0)}   z ${prop.z.toFixed(0)}   ${prop.text}`
            return
        }
        if (!ground) {
            readout.text = ""
            return
        }
        const coordinates = `x ${ground.x.toFixed(0)}   z ${ground.z.toFixed(0)}`
        const height = ground.y
        const depth = view.hasWater ? view.waterElevation - height : 0
        let levels
        if (!view.options.fromWater) {
            levels = `height ${height.toFixed(1)}`
                + (depth > 0 ? `   depth ${depth.toFixed(1)}` : "")
        } else if (depth > 0) {
            levels = `depth ${depth.toFixed(1)}`
        } else {
            levels = `height +${(-depth).toFixed(1)}`
        }
        readout.text = `${coordinates}   ${levels}`
    }

    Rectangle {
        anchors { left: parent.left; top: parent.top; margins: 8 }
        width: controls.implicitWidth + 16
        height: controls.implicitHeight + 8
        radius: 4
        color: "#c0202020"

        Row {
            id: controls
            anchors.centerIn: parent
            spacing: 12
            // complete, so nothing falls back to a light system palette
            palette {
                window: "#2a2a2a"
                windowText: "#e0e0e0"
                base: "#232323"
                alternateBase: "#2d2d2d"
                text: "#e0e0e0"
                button: "#333333"
                buttonText: "#e0e0e0"
                brightText: "#ffffff"
                highlight: "#2f7fe0"
                highlightedText: "#ffffff"
                light: "#4a4a4a"
                midlight: "#3c3c3c"
                mid: "#2a2a2a"
                dark: "#1a1a1a"
                shadow: "#000000"
                placeholderText: "#808080"
                toolTipBase: "#2a2a2a"
                toolTipText: "#e0e0e0"
                disabled.windowText: "#707070"
                disabled.text: "#707070"
                disabled.buttonText: "#707070"
            }

            CheckBox {
                anchors.verticalCenter: parent.verticalCenter
                text: "Grid"
                checked: view.options.showAxes
                onToggled: view.options.showAxes = checked
            }

            Label {
                anchors.verticalCenter: parent.verticalCenter
                text: "Step"
            }

            ComboBox {
                id: gridStep
                anchors.verticalCenter: parent.verticalCenter
                implicitContentWidthPolicy: ComboBox.WidestText
                enabled: view.options.showAxes
                model: view.options.gridSteps
                textRole: "text"
                valueRole: "value"
                onActivated: view.options.gridStep = currentValue
                Component.onCompleted: selectCurrent()

                // the model changes with the height scale and the step may coarsen with it
                function selectCurrent() {
                    currentIndex = indexOfValue(view.options.gridStep)
                }

                Connections {
                    target: view.options
                    function onGridStepChanged() { gridStep.selectCurrent() }
                    function onHeightScaleChanged() { gridStep.selectCurrent() }
                }

                delegate: ItemDelegate {
                    required property var modelData
                    required property int index
                    width: ListView.view.width
                    text: modelData.text
                    enabled: modelData.enabled
                    highlighted: gridStep.highlightedIndex === index
                }
            }

            Label {
                anchors.verticalCenter: parent.verticalCenter
                text: "Height scale"
            }

            Slider {
                anchors.verticalCenter: parent.verticalCenter
                from: 1
                to: 5
                stepSize: 0.5
                snapMode: Slider.SnapAlways
                value: view.heightScale
                onMoved: view.options.heightScale = value
            }

            Label {
                anchors.verticalCenter: parent.verticalCenter
                width: 32
                text: `${view.heightScale}×`
            }

            CheckBox {
                anchors.verticalCenter: parent.verticalCenter
                text: "From water"
                enabled: view.hasWater
                checked: view.options.fromWater
                onToggled: view.options.fromWater = checked
            }

            CheckBox {
                anchors.verticalCenter: parent.verticalCenter
                visible: view.props !== null
                text: "Props"
                checked: view.options.showProps
                onToggled: view.options.showProps = checked
            }

            CheckBox {
                anchors.verticalCenter: parent.verticalCenter
                visible: view.wrecks.length > 0
                text: "Wrecks"
                checked: view.options.showWrecks
                onToggled: view.options.showWrecks = checked
            }

            Label {
                anchors.verticalCenter: parent.verticalCenter
                visible: view.detail !== null
                text: "Detail"
            }

            ComboBox {
                id: detailLevel
                anchors.verticalCenter: parent.verticalCenter
                visible: view.detail !== null
                implicitContentWidthPolicy: ComboBox.WidestText
                model: view.detail !== null ? view.detail.details : []
                textRole: "text"
                valueRole: "value"
                onActivated: view.detail.detail = currentValue
                Component.onCompleted: selectCurrent()

                function selectCurrent() {
                    if (view.detail !== null)
                        currentIndex = indexOfValue(view.detail.detail)
                }

                Connections {
                    target: view.detail
                    function onDetailChanged() { detailLevel.selectCurrent() }
                }

                delegate: ItemDelegate {
                    required property var modelData
                    required property int index
                    width: ListView.view.width
                    text: modelData.text
                    enabled: modelData.enabled
                    highlighted: detailLevel.highlightedIndex === index
                }
            }

            ComboBox {
                id: textureSize
                anchors.verticalCenter: parent.verticalCenter
                visible: view.detail !== null
                enabled: view.detail !== null && view.detail.detail !== 0
                model: view.detail !== null ? view.detail.textureSizes : []
                displayText: `${currentText} px`
                onActivated: view.detail.textureSize = currentValue
                Component.onCompleted: selectCurrent()

                function selectCurrent() {
                    if (view.detail !== null)
                        currentIndex = indexOfValue(view.detail.textureSize)
                }

                Connections {
                    target: view.detail
                    function onTextureSizeChanged() { textureSize.selectCurrent() }
                }
            }

            ToolButton {
                id: help
                anchors.verticalCenter: parent.verticalCenter
                text: "?"

                // popups don't inherit the toolbar palette
                ToolTip {
                    visible: help.hovered
                    delay: 300
                    palette.toolTipBase: controls.palette.toolTipBase
                    palette.toolTipText: controls.palette.toolTipText
                    text: "Left-drag rotates and tilts the view,\n"
                        + "right-, middle- or Ctrl+left-drag moves the map,\n"
                        + "the wheel zooms.\n\n"
                        + (view.options.fromWater
                            ? "Heights are counted from this map's water level\n"
                                + `(${view.waterElevation.toFixed(1)} in game units): `
                                + "0 is the water surface,\n"
                                + "terrain below it shows its depth instead."
                            : "Heights are terrain elevation in game units,\n"
                                + "counted from the lowest elevation a map can have,\n"
                                + "not from the water.\n\n"
                                + (view.hasWater
                                    ? `This map's water level is ${view.waterElevation.toFixed(1)}:\n`
                                        + "terrain below it is under water,\n"
                                        + "depth = water level − height."
                                    : "This map has no water."))
                        + (view.props !== null
                            ? "\n\nProps: green rocks (mass), yellow trees (energy),\n"
                                + "grey others. Hover one for its name."
                            : "")
                        + (view.wrecks.length > 0
                            ? "\n\nWrecks: icons of the units they are made from,\n"
                                + "faded ones appear only with some lobby options."
                            : "")
                        + (view.detail !== null
                            ? "\n\nDetail: Relief adds the fine relief the preview image misses.\n"
                                + "Textures paint the map's terrain layers lit like in the game,\n"
                                + "optionally with its decals; they need Forged Alliance's game files.\n"
                                + "Full detail blends them on the GPU at the game's resolution.\n"
                                + "Larger textures take longer to make and more video memory."
                            : "")
                }
            }
        }
    }

    Rectangle {
        anchors { right: parent.right; bottom: parent.bottom; margins: 8 }
        visible: view.detail !== null && view.detail.baking
        width: loading.implicitWidth + 16
        height: loading.implicitHeight + 8
        radius: 4
        color: "#c0202020"
        palette: controls.palette

        Row {
            id: loading
            anchors.centerIn: parent
            spacing: 6

            BusyIndicator {
                anchors.verticalCenter: parent.verticalCenter
                running: parent.parent.visible
                implicitWidth: 24
                implicitHeight: 24
            }

            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: "Loading detail"
                color: "#e0e0e0"
                font.pixelSize: 14
            }
        }
    }

    Rectangle {
        anchors { left: parent.left; bottom: parent.bottom; margins: 8 }
        visible: readout.text !== ""
        width: readout.implicitWidth + 16
        height: readout.implicitHeight + 8
        radius: 4
        color: "#c0202020"

        Text {
            id: readout
            anchors.centerIn: parent
            color: "#e0e0e0"
            font.pixelSize: 14
        }
    }
}
