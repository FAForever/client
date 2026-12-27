VARYING vec2 mapPos;

void MAIN()
{
    // before the height scale, which its parent node applies
    mapPos = VERTEX.xz;
    POSITION = MODELVIEWPROJECTION_MATRIX * vec4(VERTEX, 1.0);
}
