VARYING vec2 mapPos;
VARYING float height;
VARYING float decalIndex;
VARYING float viewWidth;

void MAIN()
{
    mapPos = VERTEX.xz;
    height = VERTEX.y;
    decalIndex = UV0.x;
    viewWidth = 2.0 * -(VIEW_MATRIX * MODEL_MATRIX * vec4(VERTEX, 1.0)).z / PROJECTION_MATRIX[0][0];
    POSITION = MODELVIEWPROJECTION_MATRIX * vec4(VERTEX, 1.0);
    // the vertices are the terrain's own: nearer by a hair, so it is not drawn over them
    POSITION.z -= 0.0002 * POSITION.w;
}
