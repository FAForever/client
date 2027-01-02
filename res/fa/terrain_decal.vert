VARYING vec2 mapPos;
VARYING float height;
VARYING float decalIndex;
VARYING float viewWidth;

void MAIN()
{
    mapPos = VERTEX.xz;
    height = VERTEX.y;
    decalIndex = UV0.x;
    vec4 seen = VIEW_MATRIX * MODEL_MATRIX * vec4(VERTEX, 1.0);
    viewWidth = 2.0 * -seen.z / PROJECTION_MATRIX[0][0];
    // the vertices are the terrain's own: nearer by a hair, so it is not drawn over them
    seen.xyz *= 0.999;
    POSITION = PROJECTION_MATRIX * seen;
}
