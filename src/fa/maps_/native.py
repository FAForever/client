import logging

logger = logging.getLogger(__name__)

# built from src/fa/maps_/zigmaps, without it the slower numpy code makes map textures
try:
    import zigmaps
except ImportError:
    zigmaps = None
    logger.info("Zig map module not found, map textures take longer to make")
