"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  let stored = "";
  try { stored = localStorage.getItem("carrot_web_lang") || localStorage.getItem("language") || ""; } catch (_) {}
  const language = [stored, "zh"].map((value) => String(value || "").toLowerCase()).find((value) => /^(ko|en|zh)(-|_|$)/.test(value));

  const tr = (k, e, z) => language.startsWith("ko") ? k : language.startsWith("zh") ? z : e;
  $("title").textContent = tr("Carrot 내비게이션", "Carrot Navigation", "Carrot 導航");
  document.documentElement.lang = tr("ko", "en", "zh-Hant-TW");
  document.title = tr("Carrot · 내비게이션", "Carrot · Navigation", "Carrot · 導航");
  $("map").alt = tr("내비게이션 경로 지도", "Navigation route map", "導航路線地圖");
  $("mapFeedback").textContent = tr("지도 개선", "Improve this map", "改善此地圖");
  $("shareLink").textContent = tr("Google Maps → Carrot · 목적지 공유", "Google Maps → Carrot · Share destination", "Google Maps → Carrot · 分享目的地");
  $("latitude").placeholder = tr("위도, 예: 24.8", "Latitude, e.g. 24.8", "緯度，例如 24.8");
  $("longitude").placeholder = tr("경도, 예: 121.0", "Longitude, e.g. 121.0", "經度，例如 121.0");
  $("latitude").setAttribute("aria-label", tr("위도", "Latitude", "緯度"));
  $("longitude").setAttribute("aria-label", tr("경도", "Longitude", "經度"));
  $("searchTitle").textContent = tr("목적지 좌표 직접 입력", "Enter destination coordinates", "直接輸入目的地座標");
  $("search").textContent = tr("좌표 확인 및 전송", "Confirm and send coordinates", "確認座標並傳送");
  $("clear").textContent = tr("목적지 삭제", "Clear destination", "清除目的地");
  $("note").textContent = tr("유료 주소 검색은 비활성화되었습니다. 위도와 경도를 입력하고 위치를 확인하세요. 좌표 직접 전송은 지오코딩을 호출하지 않지만 Mapbox 경로 및 지도에는 사용량에 따라 요금이 발생할 수 있습니다.", "Paid address search is disabled. Enter latitude and longitude and verify the location. Direct coordinates do not call geocoding; Mapbox routes and maps are still billed by usage.", "已停用付費地址搜尋。請輸入緯度、經度並核對位置。直接傳座標不呼叫地理編碼；Mapbox 路線規劃與地圖仍依各自用量計費。");
  $("billingTitle").textContent = tr("Mapbox 사용량 및 요금", "Mapbox usage and billing", "Mapbox 使用量與費用");
  $("billingUsage").textContent = tr("좌표 직접 입력은 주소 검색을 사용하지 않지만 경로 계산 및 지도 사용량에 요금이 발생할 수 있습니다.", "Direct coordinates avoid geocoding; routes and map tiles may incur charges.", "直接輸入座標不呼叫 Mapbox 地址搜尋；但路線規劃與背景地圖可能計費。");
  $("billingExternal").textContent = tr("외부 내비 안내 수신은 Mapbox 검색을 사용하지 않지만 배경 지도 사용에는 요금이 발생할 수 있습니다.", "External guidance does not use Mapbox search; Mapbox base maps may still incur charges.", "外部導航的引導資料接收不使用 Mapbox 搜尋；使用 Mapbox 底圖仍可能產生費用。");
  $("billingPricing").textContent = tr("Mapbox 요금 안내", "Mapbox pricing", "Mapbox 費用說明");
  async function api(path, options) {
    const response = await fetch(`/api/navigation/${path}`, options);
    const value = await response.json();
    if (!response.ok) throw new Error(value.error || `HTTP ${response.status}`);
    return value;
  }
  function current(value) { $("current").textContent = value.destination?.place_name || tr("저장된 목적지 없음", "No saved destination", "尚無已儲存的目的地"); }
  $("form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const latitude = Number($("latitude").value), longitude = Number($("longitude").value);
    if (!$("latitude").value.trim() || !$("longitude").value.trim() || !Number.isFinite(latitude) || !Number.isFinite(longitude) || Math.abs(latitude) > 85.05112878 || Math.abs(longitude) > 180) {
      $("status").textContent = tr("유효한 위도와 경도를 입력하세요.", "Enter valid latitude and longitude.", "請輸入有效緯度與經度。"); return;
    }
    if (!window.confirm(tr(`목적지 좌표를 확인하세요: 위도 ${latitude}, 경도 ${longitude}?`, `Confirm destination coordinates: latitude ${latitude}, longitude ${longitude}?`, `確認目的地座標：緯度 ${latitude}，經度 ${longitude}？`))) return;
    $("search").disabled = true;
    try {
      current(await api("destination", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({latitude, longitude, place_name:`${latitude}, ${longitude}`})}));
      $("status").textContent = tr("좌표를 전송했습니다. 현재 위치와 경로를 기다리는 중입니다. 주소 검색은 호출하지 않았으며 지도와 경로에는 사용량에 따라 요금이 발생할 수 있습니다.", "Coordinates sent; waiting for position and route. No address search was called; maps and routes are still billed by usage.", "已傳送座標，等待目前定位與路線。未呼叫地址搜尋；地圖和路線仍依用量計費。");
    } catch (error) { $("status").textContent = error.message; }
    finally { $("search").disabled = false; }
  });
  $("clear").addEventListener("click", async () => { try { current(await api("destination", {method:"DELETE"})); $("status").textContent = ""; } catch (error) { $("status").textContent = error.message; } });
  api("destination").then(current).catch((error) => { $("status").textContent = error.message; });
  let imageUrl;
  function waiting(message) {
    $("map").hidden = true; $("map").removeAttribute("src");
    if (imageUrl) URL.revokeObjectURL(imageUrl); imageUrl = undefined;
    $("mapStatus").hidden = false; $("mapStatus").textContent = message;
  }
  waiting(tr("현재 위치와 목적지를 확인하고 있습니다.", "Checking position and destination.", "正在確認目前位置及目的地。"));
  async function refresh() {
    if (!document.hidden) {
      try {
        const response = await fetch("/api/navigation/map.png", {cache:"no-store"});
        if (response.status !== 200 && response.status !== 204) throw new Error("waiting");
        const reasons = {
          ready: tr("Nav 모델 지도 · 실시간 경로", "Nav model map · Live route", "導航模型地圖 · 即時路線"),
          tiles: tr("지도 데이터를 받지 못했습니다. Mapbox 키와 네트워크를 확인하세요.", "Map data unavailable. Check your Mapbox key and network.", "無法取得地圖資料，請檢查 Mapbox 金鑰及網路。"),
          route: tr("아래에 목적지 좌표를 입력하거나 외부 내비의 안내를 시작하세요. 키 등록만으로는 경로 지도가 표시되지 않습니다.", "Enter destination coordinates below, or start external navigation guidance. Saving keys alone does not display a route map.", "請在下方輸入目的地座標，或啟動外部導航。僅儲存金鑰不會顯示路線地圖。"),
          offroad: tr("차량의 주행 화면이 켜지면 경로 지도를 표시합니다. 먼저 아래에 목적지 좌표를 입력하세요.", "The route map is available when the vehicle's driving screen is active. Enter destination coordinates below first.", "車輛行車畫面啟用後即可顯示路線地圖。請先在下方設定目的地。"),
          waiting: tr("지도 서비스를 기다리는 중입니다. 목적지와 현재 위치를 확인하세요.", "Waiting for the map service. Check your destination and current position.", "等待地圖服務，請確認目的地及目前位置。"),
          position: tr("현재 GPS 위치를 기다리는 중입니다.", "Waiting for a current GPS position.", "等待目前 GPS 定位。"),
          instruction: tr("현재 경로의 안내를 기다리는 중입니다.", "Waiting for current route instructions.", "等待目前路線的導航指示。"),
          route_position: tr("현재 위치가 안내 경로에서 벗어나 있습니다.", "Current position is away from the route.", "目前位置已偏離路線。"),
          route_match: tr("순정 내비 안내에 맞는 주변 도로를 확인하고 있습니다.", "Matching stock navigation guidance to nearby map roads.", "正在比對原廠導航指引與附近道路。"),
          slow: tr("지도 로딩 중입니다. 잠시 기다려 주세요.", "Loading map data. Please wait.", "正在載入地圖資料。"),
        };
        const reason = response.headers.get("X-Nav-Map-Status");
        if (response.status === 200 && reason === "ready") {
          const next = URL.createObjectURL(await response.blob());
          $("map").src = next; if (imageUrl) URL.revokeObjectURL(imageUrl); imageUrl = next;
          $("map").hidden = false; $("mapStatus").hidden = true;
        } else {
          waiting(reasons[reason] || reasons.waiting);
        }
      } catch (_) { waiting(tr("지도 상태를 받지 못했습니다. 차량과의 연결을 확인하세요.", "Unable to read map status. Check your connection to the vehicle.", "無法讀取地圖狀態，請檢查與車輛的連線。")); }
    }
    setTimeout(refresh, 500);
  }
  refresh();
})();
