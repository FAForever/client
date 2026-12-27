VARYING vec2 mapPos;
VARYING vec2 decalPos;
VARYING vec4 tile;
VARYING float strength;

// 0 up to half of limit, then up to 1 at limit
float share(float width, float limit)
{
    return (clamp(width, limit * 0.5, limit) - limit * 0.5) / (limit * 0.5);
}

void MAIN()
{
    mapPos = VERTEX.xz;
    decalPos = UV0;
    tile = COLOR;
    // like the game, a decal fades out as the view gets as wide as its cut-off
    float width = 2.0 * -(VIEW_MATRIX * MODEL_MATRIX * vec4(VERTEX, 1.0)).z / PROJECTION_MATRIX[0][0];
    float cutOff = UV1.x;
    float nearCutOff = UV1.y;
    if (nearCutOff > 0.0)
        strength = share(width, nearCutOff);
    else
        strength = cutOff > 0.0 ? 1.0 - share(width, cutOff) : 0.0;
    POSITION = MODELVIEWPROJECTION_MATRIX * vec4(VERTEX, 1.0);
    // the vertices are the terrain's own: nearer by a hair, so it is not drawn over them
    POSITION.z -= 0.0002 * POSITION.w;
}
