// a colour decal over the terrain, lit and under water like it, see terrain_detail.frag
VARYING vec2 mapPos;
VARYING vec2 decalPos;
VARYING vec4 tile;
VARYING float strength;

void MAIN()
{
    if (any(lessThan(decalPos, vec2(0.0))) || any(greaterThan(decalPos, vec2(1.0))))
        discard;
    vec4 decal = texture(atlas, tile.xy + decalPos * tile.zw);

    vec4 normalDepth = texture(normals, mapPos / mapSize);
    vec3 normal = normalize(normalDepth.rgb * 2.0 - 1.0);
    vec3 light = sunColor * max(dot(normal, sunDirection), 0.0) + sunAmbience;
    light = lightingMultiplier * light + shadowColor * (1.0 - light);
    vec3 color = decal.rgb * light;

    if (hasWater > 0.5 && normalDepth.a > 0.0) {
        float width = float(textureSize(ramp, 0).x);
        float depth = normalDepth.a;
        vec4 water = texture(ramp, vec2((depth * (width - 1.0) + 0.5) / width, 0.5));
        color = mix(color, water.rgb, water.a);
        color = mix(color, surfaceColor, clamp(depth, colorLerp.x, colorLerp.y));
        color = mix(color, skyColor, skyAmount);
    }
    float alpha = decal.a * strength;
    FRAGCOLOR = vec4(clamp(color, 0.0, 1.0) * alpha, alpha);
}
