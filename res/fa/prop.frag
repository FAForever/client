VARYING vec3 worldNormal;
VARYING vec2 texCoord;

void MAIN()
{
    vec4 albedoColor = texture(albedo, texCoord);
    if (albedoColor.a < alphaRef)
        discard;
    vec3 normal = normalize(worldNormal);
    vec3 light = sunColor * max(dot(normal, sunDirection), 0.0) + sunAmbience;
    light = lightingMultiplier * light + shadowColor * (1.0 - light);
    float alpha = mix(1.0, albedoColor.a, blended);
    FRAGCOLOR = vec4(clamp(albedoColor.rgb * light, 0.0, 1.0) * alpha, alpha);
}
