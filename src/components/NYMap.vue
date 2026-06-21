<template>
  <div class="map-container">
    <div v-if="loading" class="loading">Loading map…</div>
    <div v-if="error" class="error">{{ error }}</div>

    <div class="controls">
      <label :class="{ active: layer === 'district' }" @click="setLayer('district')">
        <span class="swatch district-swatch"></span> District outline
      </label>
      <label :class="{ active: layer === 'chinese' }" @click="setLayer('chinese')">
        <span class="swatch chinese-swatch"></span> Chinese households (% Chinese)
      </label>
      <label :class="{ active: layer === 'spanish' }" @click="setLayer('spanish')">
        <span class="swatch spanish-swatch"></span> Spanish households (% Spanish)
      </label>
      <label :class="{ active: layer === 'japanese' }" @click="setLayer('japanese')">
        <span class="swatch japanese-swatch"></span> Japanese households (% Japanese proxy)
      </label>
      <label :class="{ active: layer === 'korean' }" @click="setLayer('korean')">
        <span class="swatch korean-swatch"></span> Korean households (% Korean)
      </label>
      <label :class="{ active: layer === 'young' }" @click="setLayer('young')">
        <span class="swatch young-swatch"></span> Young voters (&lt;=50 years old)
      </label>
      <label :class="{ active: layer === 'progressive' }" @click="setLayer('progressive')">
        <span class="swatch progressive-swatch"></span> Progressive primary voters (index)
      </label>
      <label :class="{ active: layer === 'democrat' }" @click="setLayer('democrat')">
        <span class="swatch democrat-swatch"></span> Registered Democrats (% of voters)
      </label>
      <label :class="{ active: layer === 'unaffiliated' }" @click="setLayer('unaffiliated')">
        <span class="swatch unaffiliated-swatch"></span> Unaffiliated voters (% of voters)
      </label>
      <label :class="{ active: layer === 'republican' }" @click="setLayer('republican')">
        <span class="swatch republican-swatch"></span> Registered Republicans (% of voters)
      </label>
    </div>

    <div id="ny-map" ref="mapEl"></div>

    <div v-if="layer !== 'district'" class="legend">
      <div class="legend-title">
        {{ layer === 'chinese'      ? '% Chinese-speaking households'
         : layer === 'spanish'      ? '% Spanish-speaking households'
         : layer === 'japanese'     ? '% Japanese-speaking households'
         : layer === 'korean'       ? '% Korean-speaking households'
         : layer === 'young'        ? '% age 18–49 (Young voters)'
         : layer === 'democrat'     ? '% Registered Democrat'
         : layer === 'republican'   ? '% Registered Republican'
         : layer === 'unaffiliated' ? '% Unaffiliated'
         :                            'Progressive / Anti-Establishment Dem Voter Index' }}
      </div>
      <div class="legend-scale">
        <span v-for="item in activeLegend" :key="item.label" class="legend-item">
          <span class="legend-color" :style="{ background: item.color }"></span>
          {{ item.label }}
        </span>
      </div>
      <div class="legend-note">
        {{ ['democrat', 'unaffiliated', 'republican'].includes(layer)
           ? 'Source: NY State Board of Elections enrollment data (Queens CDs)'
           : layer === 'progressive'
           ? 'Source: Primary election results model, Queens CDs within NY-06'
           : 'Source: ACS 2023 5-yr, Census tracts within NY-06' }}
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'

type LayerName = 'district' | 'chinese' | 'spanish' | 'japanese' | 'korean' | 'young' | 'progressive' | 'democrat' | 'unaffiliated' | 'republican'

const mapEl = ref<HTMLElement | null>(null)
const loading = ref(true)
const error = ref('')
const layer = ref<LayerName>('district')

let map: L.Map | null = null
let districtLayer: L.GeoJSON | null = null
let chineseLayer: L.GeoJSON | null = null
let spanishLayer: L.GeoJSON | null = null
let japaneseLayer: L.GeoJSON | null = null
let koreanLayer: L.GeoJSON | null = null
let youngLayer: L.GeoJSON | null = null
let progressiveLayer: L.GeoJSON | null = null
let democratLayer: L.GeoJSON | null = null
let unaffiliatedLayer: L.GeoJSON | null = null
let republicanLayer: L.GeoJSON | null = null

let demoData: any = null
let voterData: any = null

// Color scales
const chineseBreaks = [0, 5, 15, 30, 50, 100]
const chineseColors = ['#fff5eb', '#fdd0a2', '#fdae6b', '#f16913', '#a63603']

const spanishBreaks = [0, 10, 25, 45, 65, 100]
const spanishColors = ['#fff5f0', '#fca082', '#fb5b34', '#cb1a1c', '#67000d']

const japaneseBreaks = [0, 0.5, 1.0, 2.0, 3.5, 100]
const japaneseColors = ['#f7fcf5', '#c7e9b4', '#7fcdbb', '#41b6c4', '#0c2c84']

const koreanBreaks = [0, 2, 5, 10, 20, 100]
const koreanColors  = ['#f7fbff', '#deebf7', '#9ecae1', '#4292c6', '#084594']

const youngBreaks = [0, 25, 35, 45, 55, 100]
const youngColors  = ['#f7fbff', '#9ecae1', '#4292c6', '#2171b5', '#084594']

const progressiveBreaks = [0, 20, 35, 50, 60, 100]
const progressiveColors = ['#f2f0f7', '#dadaeb', '#bcbddc', '#9e9ac8', '#6a51a3']

const demBreaks = [0, 55, 65, 75, 85, 100]
const demColors = ['#edf8e9', '#bae4b3', '#74c476', '#31a354', '#006d2c']

const unaffBreaks = [0, 10, 15, 20, 25, 100]
const unaffColors = ['#feedde', '#fdbe85', '#fd8d3c', '#e6550d', '#a63603']

const repBreaks = [0, 5, 10, 15, 20, 100]
const repColors = ['#fee5d9', '#fcbba1', '#fc9272', '#fb6a4a', '#cb181d']

function colorFor(value: number, breaks: number[], colors: string[]): string {
  for (let i = 0; i < breaks.length - 1; i++) {
    if (value < breaks[i + 1]) return colors[i]
  }
  return colors[colors.length - 1]
}

const activeLegend = computed(() => {
  const [breaks, colors] =
    layer.value === 'chinese'      ? [chineseBreaks,     chineseColors]
    : layer.value === 'spanish'    ? [spanishBreaks,     spanishColors]
    : layer.value === 'japanese'   ? [japaneseBreaks,    japaneseColors]
    : layer.value === 'korean'     ? [koreanBreaks,      koreanColors]
    : layer.value === 'young'      ? [youngBreaks,       youngColors]
    : layer.value === 'democrat'   ? [demBreaks,         demColors]
    : layer.value === 'unaffiliated' ? [unaffBreaks,       unaffColors]
    : layer.value === 'republican' ? [repBreaks,         repColors]
    :                                [progressiveBreaks, progressiveColors]
  return colors.map((c, i) => ({
    color: c,
    label: `${breaks[i]}–${breaks[i + 1]}%`,
  }))
})

function buildDemoLayers() {
  if (!map) return

  if (demoData) {
    chineseLayer = L.geoJSON(demoData, {
      style: (f) => ({
        fillColor: colorFor(f?.properties.pct_chinese ?? 0, chineseBreaks, chineseColors),
        fillOpacity: 0.75,
        color: '#666',
        weight: 0.5,
      }),
      onEachFeature: (f, l) => {
        const p = f.properties
        l.bindTooltip(
          `<strong>Tract ${p.TRACT}</strong><br>` +
          `Chinese households: <b>${p.pct_chinese}%</b><br>` +
          `Pop: ${p.total_pop.toLocaleString()}`,
          { sticky: true }
        )
      },
    })

    spanishLayer = L.geoJSON(demoData, {
      style: (f) => ({
        fillColor: colorFor(f?.properties.pct_spanish ?? 0, spanishBreaks, spanishColors),
        fillOpacity: 0.75,
        color: '#666',
        weight: 0.5,
      }),
      onEachFeature: (f, l) => {
        const p = f.properties
        l.bindTooltip(
          `<strong>Tract ${p.TRACT}</strong><br>` +
          `Spanish households: <b>${p.pct_spanish}%</b><br>` +
          `Pop: ${p.total_pop.toLocaleString()}`,
          { sticky: true }
        )
      },
    })

    japaneseLayer = L.geoJSON(demoData, {
      style: (f) => ({
        fillColor: colorFor(f?.properties.pct_japanese ?? 0, japaneseBreaks, japaneseColors),
        fillOpacity: 0.75,
        color: '#666',
        weight: 0.5,
      }),
      onEachFeature: (f, l) => {
        const p = f.properties
        l.bindTooltip(
          `<strong>Tract ${p.TRACT}</strong><br>` +
          `Japanese households: <b>${p.pct_japanese}%</b><br>` +
          `Pop: ${p.total_pop.toLocaleString()}`,
          { sticky: true }
        )
      },
    })

    koreanLayer = L.geoJSON(demoData, {
      style: (f) => ({
        fillColor: colorFor(f?.properties.pct_korean ?? 0, koreanBreaks, koreanColors),
        fillOpacity: 0.75,
        color: '#666',
        weight: 0.5,
      }),
      onEachFeature: (f, l) => {
        const p = f.properties
        l.bindTooltip(
          `<strong>Tract ${p.TRACT}</strong><br>` +
          `Korean households: <b>${p.pct_korean}%</b><br>` +
          `Pop: ${p.total_pop.toLocaleString()}`,
          { sticky: true }
        )
      },
    })

    youngLayer = L.geoJSON(demoData, {
      style: (f) => ({
        fillColor: colorFor(f?.properties.pct_young ?? 0, youngBreaks, youngColors),
        fillOpacity: 0.75,
        color: '#666',
        weight: 0.5,
      }),
      onEachFeature: (f, l) => {
        const p = f.properties
        l.bindTooltip(
          `<strong>Tract ${p.TRACT}</strong><br>` +
          `Age 18–49: <b>${p.pct_young}%</b><br>` +
          `Pop: ${p.total_pop.toLocaleString()}`,
          { sticky: true }
        )
      },
    })
  }

  if (voterData) {
    progressiveLayer = L.geoJSON(voterData, {
      style: (f) => ({
        fillColor: f?.properties.pct_progressive != null
          ? colorFor(f.properties.pct_progressive, progressiveBreaks, progressiveColors)
          : '#ccc',
        fillOpacity: 0.75,
        color: '#666',
        weight: 0.5,
      }),
      onEachFeature: (f, l) => {
        const p = f.properties
        l.bindTooltip(
          `<strong>${p.community_district}</strong><br>` +
          (p.pct_progressive != null
            ? `Progressive Primary Index: <b>${p.pct_progressive}%</b>`
            : 'No residential data'),
          { sticky: true }
        )
      },
    })

    democratLayer = L.geoJSON(voterData, {
      style: (f) => ({
        fillColor: f?.properties.pct_dem != null
          ? colorFor(f.properties.pct_dem, demBreaks, demColors)
          : '#ccc',
        fillOpacity: 0.75,
        color: '#666',
        weight: 0.5,
      }),
      onEachFeature: (f, l) => {
        const p = f.properties
        l.bindTooltip(
          `<strong>${p.community_district}</strong><br>` +
          (p.pct_dem != null
            ? `Registered Democrat: <b>${p.pct_dem}%</b>`
            : 'No residential data'),
          { sticky: true }
        )
      },
    })

    unaffiliatedLayer = L.geoJSON(voterData, {
      style: (f) => ({
        fillColor: f?.properties.pct_unaffiliated != null
          ? colorFor(f.properties.pct_unaffiliated, unaffBreaks, unaffColors)
          : '#ccc',
        fillOpacity: 0.75,
        color: '#666',
        weight: 0.5,
      }),
      onEachFeature: (f, l) => {
        const p = f.properties
        l.bindTooltip(
          `<strong>${p.community_district}</strong><br>` +
          (p.pct_unaffiliated != null
            ? `Unaffiliated Voters: <b>${p.pct_unaffiliated}%</b>`
            : 'No residential data'),
          { sticky: true }
        )
      },
    })

    republicanLayer = L.geoJSON(voterData, {
      style: (f) => ({
        fillColor: f?.properties.pct_rep != null
          ? colorFor(f.properties.pct_rep, repBreaks, repColors)
          : '#ccc',
        fillOpacity: 0.75,
        color: '#666',
        weight: 0.5,
      }),
      onEachFeature: (f, l) => {
        const p = f.properties
        l.bindTooltip(
          `<strong>${p.community_district}</strong><br>` +
          (p.pct_rep != null
            ? `Registered Republican: <b>${p.pct_rep}%</b>`
            : 'No residential data'),
          { sticky: true }
        )
      },
    })
  }
}

function setLayer(name: LayerName) {
  if (!map) return
  layer.value = name
  chineseLayer?.remove()
  spanishLayer?.remove()
  japaneseLayer?.remove()
  koreanLayer?.remove()
  youngLayer?.remove()
  progressiveLayer?.remove()
  democratLayer?.remove()
  unaffiliatedLayer?.remove()
  republicanLayer?.remove()
  districtLayer?.remove()

  if (name === 'district') {
    districtLayer?.addTo(map)
  } else {
    if (name === 'chinese') chineseLayer?.addTo(map)
    else if (name === 'spanish') spanishLayer?.addTo(map)
    else if (name === 'japanese') japaneseLayer?.addTo(map)
    else if (name === 'korean') koreanLayer?.addTo(map)
    else if (name === 'young') youngLayer?.addTo(map)
    else if (name === 'progressive') progressiveLayer?.addTo(map)
    else if (name === 'democrat') democratLayer?.addTo(map)
    else if (name === 'unaffiliated') unaffiliatedLayer?.addTo(map)
    else if (name === 'republican') republicanLayer?.addTo(map)

    districtLayer?.addTo(map)
  }
}

watch(layer, setLayer)

onMounted(async () => {
  if (!mapEl.value) return

  map = L.map(mapEl.value).setView([40.73, -73.82], 12)
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    maxZoom: 18,
  }).addTo(map)

  try {
    const [districtRes, demoRes] = await Promise.all([
      fetch('/ny06.geojson'),
      fetch('/ny06-demo.geojson'),
    ])
    if (!districtRes.ok) throw new Error(`district HTTP ${districtRes.status}`)
    if (!demoRes.ok)     throw new Error(`demo HTTP ${demoRes.status}`)

    const districtGeojson = await districtRes.json()
    demoData = await demoRes.json()

    const voterRes = await fetch('/ny06-voters.geojson').catch(() => null)
    if (voterRes?.ok) voterData = await voterRes.json()

    districtLayer = L.geoJSON(districtGeojson, {
      style: { color: '#c0392b', weight: 3, fillOpacity: 0, interactive: false },
    })

    buildDemoLayers()
    setLayer('district')

    districtLayer!.addTo(map)
    map.fitBounds(districtLayer!.getBounds(), { padding: [30, 30] })

  } catch (e: any) {
    error.value = `Failed to load map data: ${e.message}`
  } finally {
    loading.value = false
  }
})

onUnmounted(() => {
  map?.remove()
})
</script>

<style scoped>
.map-container {
  display: flex;
  flex-direction: column;
  align-items: center;
  font-family: sans-serif;
}

.controls {
  display: flex;
  gap: 1rem;
  margin-bottom: 0.5rem;
  flex-wrap: wrap;
  justify-content: center;
}

.controls label {
  cursor: pointer;
  padding: 5px 12px;
  border-radius: 4px;
  border: 1px solid #ccc;
  font-size: 13px;
  display: flex;
  align-items: center;
  gap: 6px;
  user-select: none;
  background: #f9f9f9;
}

.controls label.active {
  border-color: #333;
  background: #fff;
  font-weight: 600;
}

.swatch {
  display: inline-block;
  width: 14px;
  height: 14px;
  border-radius: 2px;
}

.district-swatch     { background: #c0392b; }
.chinese-swatch      { background: #f16913; }
.spanish-swatch      { background: #fb5b34; }
.japanese-swatch     { background: #41b6c4; }
.korean-swatch       { background: #4292c6; }
.young-swatch        { background: #2171b5; }
.progressive-swatch  { background: #9e9ac8; }
.democrat-swatch     { background: #31a354; }
.unaffiliated-swatch { background: #fd8d3c; }
.republican-swatch   { background: #fb6a4a; }

#ny-map {
  width: 700px;
  height: 550px;
  border: 1px solid #ccc;
  border-radius: 4px;
}

.loading, .error { margin-bottom: 0.5rem; color: #555; }
.error { color: #c0392b; }

.legend {
  margin-top: 0.5rem;
  font-size: 12px;
  text-align: center;
}

.legend-title { font-weight: 600; margin-bottom: 4px; }

.legend-scale {
  display: flex;
  gap: 4px;
  justify-content: center;
  flex-wrap: wrap;
}

.legend-item {
  display: flex;
  align-items: center;
  gap: 3px;
}

.legend-color {
  display: inline-block;
  width: 16px;
  height: 12px;
  border: 1px solid #aaa;
}

.legend-note { color: #888; margin-top: 4px; font-size: 11px; }
</style>
