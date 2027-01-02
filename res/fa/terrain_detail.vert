VARYING vec2 mapPos;
VARYING float height;

void MAIN()
{
    // before the height scale, which its parent node applies
    mapPos = VERTEX.xz;
    height = VERTEX.y;
    POSITION = MODELVIEWPROJECTION_MATRIX * vec4(VERTEX, 1.0);
}
