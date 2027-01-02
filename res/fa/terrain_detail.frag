// the game's terrain shader: strata blended by the masks, lit, then water; decals are drawn over it
VARYING vec2 mapPos;
VARYING float height;

void MAIN()
{
    vec2 uv = mapPos / mapSize;
    // weights count from the masks' middle
    vec4 low = clamp(texture(mask0, uv) * 2.0 - 1.0, 0.0, 1.0);
    vec4 high = clamp(texture(mask1, uv) * 2.0 - 1.0, 0.0, 1.0);
    vec3 albedo = texture(stratum0, mapPos / scale0).rgb;
    albedo = mix(albedo, texture(stratum1, mapPos / scale1).rgb, low.r);
    albedo = mix(albedo, texture(stratum2, mapPos / scale2).rgb, low.g);
    albedo = mix(albedo, texture(stratum3, mapPos / scale3).rgb, low.b);
    albedo = mix(albedo, texture(stratum4, mapPos / scale4).rgb, low.a);
    albedo = mix(albedo, texture(stratum5, mapPos / scale5).rgb, high.r);
    albedo = mix(albedo, texture(stratum6, mapPos / scale6).rgb, high.g);
    albedo = mix(albedo, texture(stratum7, mapPos / scale7).rgb, high.b);
    albedo = mix(albedo, texture(stratum8, mapPos / scale8).rgb, high.a);
    vec4 upper = texture(stratum9, mapPos / scale9);
    albedo = mix(albedo, upper.rgb, upper.a);

    vec2 across = vec2(texture(normalX, uv).r, texture(normalZ, uv).r) * 2.0 - 1.0;
    vec3 normal = normalize(vec3(across.x, sqrt(max(1.0 - dot(across, across), 0.0)), across.y));
    vec3 light = sunColor * max(dot(normal, sunDirection), 0.0) + sunAmbience;
    light = lightingMultiplier * light + shadowColor * (1.0 - light);
    vec3 color = albedo * light;

    if (hasWater > 0.5 && height < waterLevels.x) {
        float depth = clamp(
            (waterLevels.x - height) / max(waterLevels.x - waterLevels.y, 1e-3), 0.0, 1.0
        );
        // from the first texel's center to the last one's
        float width = float(textureSize(ramp, 0).x);
        vec4 water = texture(ramp, vec2((depth * (width - 1.0) + 0.5) / width, 0.5));
        color = mix(color, water.rgb, water.a);
        color = mix(color, surfaceColor, clamp(depth, colorLerp.x, colorLerp.y));
        color = mix(color, skyColor, skyAmount);
    }
    FRAGCOLOR = vec4(clamp(color, 0.0, 1.0), 1.0);
}
