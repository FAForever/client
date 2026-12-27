// a colour decal over the terrain, lit and under water like it, see terrain_detail.frag
VARYING vec2 mapPos;
VARYING float height;
VARYING float decalIndex;
VARYING float viewWidth;

// 0 up to half of limit, then up to 1 at limit
float share(float width, float limit)
{
    return (clamp(width, limit * 0.5, limit) - limit * 0.5) / (limit * 0.5);
}

void MAIN()
{
    int index = int(decalIndex + 0.5);
    int perRow = textureSize(decalValues, 0).x / 3;
    ivec2 at = ivec2(index % perRow * 3, index / perRow);
    vec4 frame = texelFetch(decalValues, at, 0);
    vec4 turnTile = texelFetch(decalValues, at + ivec2(1, 0), 0);
    vec4 tileCutOff = texelFetch(decalValues, at + ivec2(2, 0), 0);

    vec2 offset = mapPos - frame.xy;
    vec2 decalPos = vec2(
        offset.x * turnTile.x - offset.y * turnTile.y,
        offset.x * turnTile.y + offset.y * turnTile.x
    ) / frame.zw;
    if (any(lessThan(decalPos, vec2(0.0))) || any(greaterThan(decalPos, vec2(1.0))))
        discard;
    vec4 decal = texture(atlas, turnTile.zw + decalPos * tileCutOff.xy);

    vec2 uv = mapPos / mapSize;
    vec2 across = vec2(texture(normalX, uv).r, texture(normalZ, uv).r) * 2.0 - 1.0;
    vec3 normal = normalize(vec3(across.x, sqrt(max(1.0 - dot(across, across), 0.0)), across.y));
    vec3 light = sunColor * max(dot(normal, sunDirection), 0.0) + sunAmbience;
    light = lightingMultiplier * light + shadowColor * (1.0 - light);
    vec3 color = decal.rgb * light;

    if (hasWater > 0.5 && height < waterLevels.x) {
        float depth = clamp(
            (waterLevels.x - height) / max(waterLevels.x - waterLevels.y, 1e-3), 0.0, 1.0
        );
        float width = float(textureSize(ramp, 0).x);
        vec4 water = texture(ramp, vec2((depth * (width - 1.0) + 0.5) / width, 0.5));
        color = mix(color, water.rgb, water.a);
        color = mix(color, surfaceColor, clamp(depth, colorLerp.x, colorLerp.y));
        color = mix(color, skyColor, skyAmount);
    }
    // like the game, a decal fades out as the view gets as wide as its cut-off
    float cutOff = tileCutOff.z;
    float nearCutOff = tileCutOff.w;
    float strength;
    if (nearCutOff > 0.0)
        strength = share(viewWidth, nearCutOff);
    else
        strength = cutOff > 0.0 ? 1.0 - share(viewWidth, cutOff) : 0.0;
    float alpha = decal.a * strength;
    FRAGCOLOR = vec4(clamp(color, 0.0, 1.0) * alpha, alpha);
}
