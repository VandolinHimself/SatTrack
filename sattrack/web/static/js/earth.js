/* global Cesium */
"use strict";

const SatTrackEarth = (() => {
  const imagery = "https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer";
  const elevation = "https://elevation3d.arcgis.com/arcgis/rest/services/WorldElevation3D/Terrain3D/ImageServer";

  function install(viewer) {
    const { scene, imageryLayers } = viewer;
    const { globe } = scene;
    // Cesium normally renders at CSS resolution, even on high-DPI displays.
    // Keep the drawing buffer bounded on 4K monitors and mobile GPUs.
    const compact = matchMedia("(max-width: 900px)").matches;
    function adjustResolution() {
      const pixels = Math.max(1, scene.canvas.clientWidth * scene.canvas.clientHeight);
      const budget = compact ? 2600000 : 8500000;
      const native = Math.max(devicePixelRatio, compact ? 1 : 1.25);
      viewer.resolutionScale = Math.min(native, 2, Math.sqrt(budget / pixels));
      scene.requestRender();
    }
    viewer.useBrowserRecommendedResolution = true;
    adjustResolution();
    const resize = new ResizeObserver(adjustResolution);
    resize.observe(viewer.container);
    globe.maximumScreenSpaceError = compact ? 1.35 : 1.0;
    globe.tileCacheSize = compact ? 180 : 450;
    globe.preloadAncestors = true;
    globe.showGroundAtmosphere = true;
    globe.baseColor = Cesium.Color.fromCssColorString("#0d3051");
    globe.depthTestAgainstTerrain = true;
    scene.skyAtmosphere.show = true;
    scene.skyAtmosphere.perFragmentAtmosphere = !compact;
    scene.backgroundColor = Cesium.Color.fromCssColorString("#030813");
    scene.fog.enabled = true;
    scene.fog.density = 0.00012;
    scene.fog.screenSpaceErrorFactor = 0.5;
    scene.msaaSamples = compact ? 2 : 4;
    scene.postProcessStages.fxaa.enabled = !scene.msaaSupported;
    const lightButton = document.getElementById("globe-light-btn");
    let nightLayer = null;
    let loadingNight = false;
    async function loadNightLights() {
      if (nightLayer || loadingNight) return;
      loadingNight = true;
      try {
        const provider = await Cesium.SingleTileImageryProvider.fromUrl("/static/images/black-marble.jpg", {
          credit: "NASA Earth Observatory · Black Marble 2016, NASA/NOAA VIIRS",
        });
        nightLayer = new Cesium.ImageryLayer(provider, {
          dayAlpha: 0, nightAlpha: 0.92, brightness: 2.65, show: false,
        });
        imageryLayers.add(nightLayer);
        scene.requestRender();
      } catch (error) {
        console.warn("Night lights unavailable", error);
      } finally {
        loadingNight = false;
      }
    }
    const sun = scene.light;
    const fill = new Cesium.DirectionalLight({
      direction: new Cesium.Cartesian3(0, 0, -1), intensity: 2.3,
    });
    // A camera-relative studio light keeps models legible over a dark station.
    // Users can switch to the real solar direction, including the terminator.
    const lightOffset = new Cesium.Cartesian3();
    scene.preRender.addEventListener(() => {
      if (scene.light !== fill) return;
      const camera = scene.camera;
      Cesium.Cartesian3.multiplyByScalar(camera.upWC, 0.85, lightOffset);
      Cesium.Cartesian3.subtract(camera.directionWC, lightOffset, fill.direction);
      Cesium.Cartesian3.normalize(fill.direction, fill.direction);
    });
    function setLight(enabled) {
      scene.light = enabled ? sun : fill;
      globe.enableLighting = enabled;
      globe.dynamicAtmosphereLighting = enabled;
      globe.dynamicAtmosphereLightingFromSun = enabled;
      globe.lightingFadeOutDistance = 0;
      globe.lightingFadeInDistance = 50000;
      if (enabled) void loadNightLights();
      lightButton.setAttribute("aria-pressed", String(enabled));
      scene.requestRender();
    }
    setLight(false);
    lightButton.onclick = () => setLight(!globe.enableLighting);

    const status = document.getElementById("map-source");
    let surface = "Loading Earth";
    const ellipsoid = viewer.terrainProvider;
    let relief = null;
    let detail = null;
    let baseReady = false;
    function showSource() {
      const source = baseReady && (!detail || !detail.show) ? "NASA Blue Marble" : surface;
      status.textContent = source + (viewer.terrainProvider === relief ? " · 3D terrain" : "");
      scene.requestRender();
    }
    function updateLayers() {
      const camera = scene.camera.positionCartographic;
      // ArcGIS elevation uses Web Mercator, which stops at ±85.05°. At
      // orbital and polar viewpoints use a complete geographic ellipsoid.
      const altitude = camera.height;
      if (nightLayer) {
        // The city-light composite is a historic global map. Fade it out for
        // close inspection so it never obscures detailed aerial photography.
        nightLayer.alpha = Cesium.Math.clamp((altitude - 500000) / 1800000, 0, 1);
        nightLayer.show = globe.enableLighting && nightLayer.alpha > 0;
      }
      const near = altitude < (viewer.terrainProvider === relief ? 1500000 : 1200000);
      const useRelief = relief && near && Math.abs(camera.latitude) < Cesium.Math.toRadians(78);
      const terrain = useRelief ? relief : ellipsoid;
      if (viewer.terrainProvider !== terrain) {
        viewer.terrainProvider = terrain;
        showSource();
      }
      if (detail && baseReady) {
        const alpha = Cesium.Math.clamp((8000000 - altitude) / 4000000, 0, 1);
        detail.alpha = alpha;
        if (detail.show !== (alpha > 0)) {
          detail.show = alpha > 0;
          showSource();
        }
      }
    }
    scene.preUpdate.addEventListener(updateLayers);
    showSource();

    // Terrain changes invalidate Cesium's entire tile tree. Retain a small
    // textured globe below the deepest ocean trench until the new tiles cover
    // it. This also fills the gaps at the limits of Web Mercator coverage.
    const texture = "/static/images/blue-marble.jpg";
    const support = Cesium.MaterialAppearance.MaterialSupport.TEXTURED;
    scene.primitives.add(new Cesium.Primitive({
      // The normal terrain occluder would discard this entire inner mesh
      // while the terrain that should be hiding it is still loading.
      cull: false,
      allowPicking: false,
      asynchronous: false,
      geometryInstances: new Cesium.GeometryInstance({
        geometry: new Cesium.RectangleGeometry({
          rectangle: Cesium.Rectangle.MAX_VALUE,
          vertexFormat: support.vertexFormat,
          height: -95000,
          granularity: Cesium.Math.toRadians(2),
        }),
      }),
      appearance: new Cesium.MaterialAppearance({
        materialSupport: support,
        material: Cesium.Material.fromType("Image", { image: texture }),
        flat: true,
        translucent: false,
      }),
    }));

    // Start independently. A tile outage must never delay the receiver UI,
    // prevent camera navigation, or leave a solid blue ellipsoid.
    Cesium.SingleTileImageryProvider.fromUrl(texture, {
      credit: "NASA Earth Observatory · Blue Marble, Reto Stöckli",
    }).then((provider) => {
      imageryLayers.addImageryProvider(provider, 0);
      baseReady = true;
      if (surface === "Loading Earth") surface = "NASA Blue Marble";
      showSource();
    }).catch((error) => console.warn("NASA base texture unavailable", error));

    // Read the full native tile pyramid from the server. Missing levels fall
    // back to the last available ancestor instead of a stretched blank tile.
    Cesium.ArcGisMapServerImageryProvider.fromUrl(imagery, {
      enablePickFeatures: false,
    }).then((provider) => {
      const layer = new Cesium.ImageryLayer(provider, {
        maximumAnisotropy: 16,
        contrast: 1.06,
        saturation: 1.12,
        brightness: 1.04,
      });
      imageryLayers.add(layer);
      detail = layer;
      surface = "World Imagery";
      showSource();
      provider.errorEvent.addEventListener((event) => {
        if (event.level === 0 && imageryLayers.contains(layer)) {
          imageryLayers.remove(layer);
          detail = null;
          surface = "NASA Blue Marble";
          showSource();
        }
      });
    }).catch((error) => console.warn("High-resolution imagery unavailable", error));

    Cesium.ArcGISTiledElevationTerrainProvider.fromUrl(elevation).then((provider) => {
      provider.errorEvent.addEventListener((event) => {
        if (event.level === 0 && relief === provider) {
          relief = null;
          viewer.terrainProvider = ellipsoid;
          showSource();
        }
      });
      relief = provider;
      updateLayers();
      showSource();
    }).catch((error) => console.warn("Elevation unavailable", error));
  }

  return { install };
})();
