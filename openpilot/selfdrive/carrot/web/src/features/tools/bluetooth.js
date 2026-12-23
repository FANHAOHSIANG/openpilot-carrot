import { mappingButtons, gestureToken, splitGesture, learnEvents, REMOTE_ACTIONS, gestureOptions } from "./bluetooth_mapping.js";

const WORDS = {
  zh: {
    obdHowTitle: "OBD2 轉接器連線", obdSteps: "將相容的藍牙 ELM327 轉接器插入 OBD2 接頭；若已連到手機診斷 App，請先中斷連線。\n停穩並解除巡航後，按「搜尋裝置（30 秒）」。\n找到轉接器後，按「用作 OBD2 轉接器」。BLE 版通常不必輸入配對碼。\n若轉接器要求 PIN，請選「用作 OBD2 轉接器（PIN 配對）」。\n到「工具 → OBD 診斷器」查看連線狀態。要停止收集資料，選「不使用」。", remoteHow: "要設定遙控器，請選「用作藍牙遙控器」，配對後即可設定按鍵。",
    obdUse: "用作 OBD2 轉接器", obdPinUse: "用作 OBD2 轉接器（PIN 配對）", obdTag: "OBD2 轉接器", obdNone: "未選擇 OBD2 轉接器",
    obdOff: "不使用", remoteUse: "用作藍牙遙控器", remoteSettings: "遙控器設定",
    forgetConfirm: "要刪除此裝置的配對、按鍵對應和 OBD2 設定嗎？", obdHint: "可能是 ELM327（FFF0）",
    fwCurrent: "韌體已是最新版本", fwUpdating: "正在更新韌體", fwVerify: "等待驗證韌體更新",
    b1Register: "註冊 B1 自動連線", b1Forget: "解除 B1 自動連線",
    blinkerLeft: "開啟左方向燈", blinkerRight: "開啟右方向燈", blinkRequested: "已轉送方向燈請求",
    doubleEnabled: "啟用雙擊", longEnabled: "啟用長按",
    fastHelp: "兩項皆關閉時，按鍵按下即執行一次。觸控方向在辨識後立即執行，輕觸則在放開時執行。停用的手勢對應設定會保留。",
    blinkHelp: "在支援 Jetson USB-CAN／B1 的車輛上控制實體方向燈。快速輸入相反方向時，待目前閃爍結束後執行最新請求（最多等待 3.2 秒）。方向燈自動控制模式 1／2 會維持在 5 km/h 以下或等於 5 km/h 時啟動的方向燈，直到轉彎完成；再次按同一按鍵可取消。原廠撥桿優先。既有變換車道設定可能會對實際方向燈訊號作出反應。",
    title: "藍牙連線", close: "關閉", scan: "搜尋裝置（30 秒）", on: "啟用藍牙", off: "停用藍牙",
    help: "請在車輛靜止且巡航輔助已解除時設定。啟用按鍵對應會攔截該裝置原有的觸控、鍵盤及音量輸入。變換車道仍遵循既有車速、盲區及轉向條件。手機可配對，但不提供通話、音訊或網路功能。",
    empty: "請將裝置切換至配對模式後搜尋。必要時先解除與原手機的連線。",
    pair: "配對", connect: "連線", disconnect: "中斷連線", forget: "刪除裝置", paired: "已配對", connected: "已連線",
    profile: "輸入類型", generic: "一般鍵盤／HID", enabled: "使用 Carrot 按鍵對應（攔截原始 HID 輸入）",
    save: "儲存按鍵對應", saved: "已儲存", test: "學習／測試按鍵（120 秒）", stop: "結束測試", waiting: "正在準備測試…",
    testing: "測試模式：不會傳送車輛指令。按下並放開按鍵後，輸入會顯示在下方；新按鍵會自動加入清單。",
    idle: "等待輸入", blocked: "設定需要即時確認車輛靜止、巡航輔助已解除，以及輸入服務正常。",
    grabbed: "正在獨占 HID 輸入", inactive: "等待 HID 輸入攔截（請確認連線與按鍵對應設定）",
    learnHelp: "測試前請先儲存輸入類型及按鍵對應。一般 HID 裝置需在測試時按下並放開各按鍵以學習。修改功能後須再次儲存才會生效。Yiser-J6 是否支援長按，取決於遙控器回報的實際事件。",
    none: "不執行動作", accelCruise: "巡航＋（accelCruise）", decelCruise: "巡航－（decelCruise）",
    laneLeft: "向左變換車道", laneRight: "向右變換車道", paddleDecel: "撥片減速", gapAdjustCruise: "巡航跟車距離",
    up: "上", down: "下", left: "左", right: "右", center: "中央", "1": "1", "2": "2",
    cancel: "取消", confirm: "確認", pin: "PIN／配對碼", prompt: "確認配對", display: "請輸入另一部裝置顯示的代碼，或確認下方代碼。",
    scanning: "搜尋中", ready: "已就緒", unavailable: "藍牙介面卡無法使用", noService: "輸入服務未執行",
    unsaved: "請先儲存修改", sent: "已傳送車輛指令", testEvent: "測試輸入", ignored: "未傳送指令", battery: "電量",
    single: "短按", double: "雙擊", long: "長按", carrotCruise: "CarrotCruise（進入加速限制模式）",
    gestures: "雙擊須在兩次放開按鍵的間隔 350 毫秒內完成。設定雙擊功能後，短按也會延遲 350 毫秒。若已設定長按功能，持續按住 700 毫秒後執行。巡航＋／－（含 10 單位調整）之後每 500 毫秒重複一次；其他功能只執行一次。放開按鍵或中斷連線即停止重複。操作踏板或方向盤按鍵、解除巡航輔助或經過 10 秒後，須放開並重新按下。不回報按住時間的遙控器無法辨識長按。測試模式會辨識所有按鍵的三種手勢。",
    multi: "可使用多個裝置並分別儲存按鍵對應（最多儲存 16 部；實際同時連線數量取決於硬體）。指令依序處理，超過 400 毫秒即失效。按鍵學習測試僅適用於選定裝置，其他已啟用的裝置仍會運作。",
    carrotHelp: "CarrotCruise 進入既有加速限制模式。再次按下仍維持該模式；巡航＋可退出。實際加速限制依既有車型支援及 CarrotCruiseDecel 設定而定。",
    mappingOn: "按鍵對應已啟用", mappingOff: "按鍵對應已停用", receiving: "正在接收輸入",
    accelCruiseLong: "長按巡航＋（10 單位調整）", decelCruiseLong: "長按巡航－（10 單位調整）",
    gapAdjustCruiseLong: "長按跟車距離（循環切換駕駛模式）", lfaButton: "LFA 按鍵", lfaButtonLong: "長按 LFA（切換車道線模式）",
    cancelCruise: "取消巡航", cancelLong: "長按取消（解除巡航及轉向輔助）",
    buttonHelp: "巡航輔助關閉時，巡航＋／－會依既有啟用條件提出啟用請求。原廠按鍵長按動作可獨立選擇，例如遙控器短按可執行一次巡航＋長按動作，不必額外等待。LFA 及跟車距離動作遵循既有設定。",
    b1State_idle: "空閒", b1State_connecting: "連接中", b1State_ready: "就緒", b1State_sending: "發送中",
    b1State_waiting: "等待響應", b1State_driver_override: "駕駛員接管優先", b1State_error: "錯誤", b1State_missing: "未連接",
    keyPrefix: "按鍵", swipePrefix: "滑動", tapPrefix: "點擊",
  },
  ko: {
    obdHowTitle: "OBD2 동글 연결 순서",
    obdSteps: "OBD 포트에 블루투스 ELM327 동글을 꽂습니다. 폰 앱은 끄세요(동글은 한 기기에만 붙습니다).\n정차·크루즈 해제 상태에서 ‘장치 검색 (30초)’을 누릅니다.\n내 동글을 찾아 ‘OBD2 동글로 사용’을 누릅니다. 페어링은 필요 없습니다. 고르면 OBD 수집이 켜집니다.\n폰에서 PIN(보통 1234)을 넣고 쓰던 동글이면 ‘OBD2 동글로 사용 (PIN 페어링)’을 눌러 PIN을 넣습니다.\n주행 중 1분 안에 C4 화면 오른쪽 검은 칸에 값이 나오면 끝입니다. 진단기는 도구 > OBD 진단기에 있습니다.\nOBD를 끄려면 ‘사용 안 함’, 동글을 바꾸려면 ‘삭제’를 누르고 새로 고릅니다.",
    remoteHow: "블루투스 리모컨: ‘블루투스 리모컨으로 사용’을 누르면 페어링 후 리모컨 설정이 열립니다.",
    obdUse: "OBD2 동글로 사용", obdPinUse: "OBD2 동글로 사용 (PIN 페어링)", obdTag: "OBD2 동글", obdNone: "OBD2 동글: 선택 안 됨", obdOff: "사용 안 함", remoteUse: "블루투스 리모컨으로 사용", remoteSettings: "리모컨 설정",
    forgetConfirm: "이 장치의 저장된 연결 정보(페어링, 리모컨 매핑, OBD2 동글 지정)를 지웁니다. 장치는 다시 검색하면 목록에 나오고, 새로 고를 수 있습니다.", obdHint: "ELM327 추정 (FFF0)",
    fwCurrent: "펌웨어 최신", fwUpdating: "펌웨어 업데이트 중", fwVerify: "업데이트 확인 대기",
    b1Register: "B1 자동 연결 등록", b1Forget: "B1 자동 연결 해제",
    blinkerLeft: "왼쪽 방향지시등 켜기", blinkerRight: "오른쪽 방향지시등 켜기",
    blinkRequested: "방향지시등 요청 전달",
    doubleEnabled: "더블클릭 사용", longEnabled: "길게 누르기 사용",
    fastHelp: "두 옵션을 끄면 키 버튼은 누르는 즉시 한 번 실행합니다. 터치 방향은 판별되는 즉시 실행하며, 터치 탭은 뗄 때 실행합니다. 꺼둔 동작의 매핑은 보존됩니다.",
    blinkHelp: "지원하는 젯슨 USB-CAN/B1 차량에서 실제 방향지시등을 조작합니다. 반대 방향을 빠르게 누르면 현재 점멸 종료 후 가장 최근 요청을 실행합니다(대기 최대 3.2초). 깜박이 자동제어 1·2에서는 5km/h 이하에서 켠 신호를 회전 완료까지 유지하며 같은 버튼으로 취소합니다. 순정 레버가 우선합니다. 실제 깜박이 입력에 기존 차로변경 설정이 반응할 수 있습니다.",
    title: "블루투스 연결", close: "닫기", scan: "장치 검색 (30초)", on: "블루투스 켜기", off: "블루투스 끄기",
    help: "정차하고 크루즈를 해제한 상태에서 설정하세요. 매핑을 켜면 해당 장치의 원래 터치·키보드·볼륨 입력을 차단합니다. 차로변경은 기존 속도·측후방·조향 조건을 따릅니다. 휴대폰도 페어링할 수 있지만 통화·오디오·네트워크 기능은 제공하지 않습니다.",
    empty: "장치를 페어링 모드로 놓고 검색하세요. 기존 휴대폰에 연결되어 있다면 그 연결을 해제하세요.",
    pair: "페어링", connect: "연결", disconnect: "연결 해제", forget: "삭제", paired: "페어링됨", connected: "연결됨",
    profile: "입력 종류", generic: "일반 키보드 / HID", enabled: "캐럿 매핑 사용 (원래 HID 입력 차단)",
    save: "매핑 저장", saved: "저장했습니다", test: "키 등록 / 시험 시작 (120초)", stop: "시험 종료", waiting: "시험 준비 중…",
    testing: "시험 중: 차량 명령은 보내지 않습니다. 버튼을 누르면 아래에 표시됩니다. 새 키는 자동으로 목록에 추가됩니다.",
    idle: "입력 대기", blocked: "정차·크루즈 해제 상태 또는 입력 서비스가 확인되지 않아 설정할 수 없습니다.",
    grabbed: "HID 입력 독점 중", inactive: "입력 독점 대기 (연결·매핑 사용 여부 확인)", learnHelp: "먼저 입력 종류와 매핑을 저장한 뒤 시험을 시작하세요. 일반 HID는 시험 중 버튼을 눌렀다 떼어 등록합니다. 변경한 기능은 다시 저장해야 적용됩니다. Yiser-J6의 길게 누르기 지원 여부는 리모컨이 보내는 실제 입력에 따라 다릅니다.",
    none: "사용 안 함", accelCruise: "크루즈 + (accelCruise)", decelCruise: "크루즈 − (decelCruise)",
    laneLeft: "왼쪽 차로변경", laneRight: "오른쪽 차로변경", paddleDecel: "패들 감속", gapAdjustCruise: "크루즈 갭",
    up: "위", down: "아래", left: "왼쪽", right: "오른쪽", center: "중앙", "1": "1", "2": "2",
    cancel: "취소", confirm: "확인", pin: "PIN / 패스키", prompt: "페어링 확인", display: "상대 장치에 표시된 번호를 입력하거나 아래 번호를 확인하세요.",
    scanning: "검색 중", ready: "준비", unavailable: "블루투스 어댑터를 사용할 수 없습니다", noService: "입력 서비스가 실행되지 않았습니다",
    unsaved: "변경 내용을 저장하세요", sent: "차량 명령 전달", testEvent: "시험 입력", ignored: "명령 미전달", battery: "배터리",
    single: "짧게 누르기", double: "더블클릭", long: "길게 누르기", carrotCruise: "CarrotCruise (가속 제한 진입)",
    gestures: "더블클릭은 두 번의 뗌 간격이 350ms 이내일 때 인식합니다. 더블클릭을 지정한 키는 짧게 누르기도 350ms 기다립니다. ‘길게 누르기’에 기능을 지정하면 누른 채 700ms 후 실행합니다. 크루즈 +/−(10단위 동작 포함)는 이후 500ms 간격으로 반복하고, 나머지 기능은 한 번만 실행합니다. 버튼을 떼거나 연결이 끊기면 반복을 멈춥니다. 페달·핸들 버튼 조작, 크루즈 해제 또는 10초 경과 후에는 떼었다 다시 눌러야 합니다. 누름 시간을 보내지 않는 리모컨은 길게 누르기를 구분할 수 없습니다. 시험 중에는 모든 키에서 세 동작을 구분합니다.",
    multi: "여러 장치를 함께 사용할 수 있으며 장치별로 매핑을 저장합니다 (최대 16개 등록, 실제 동시 연결 수는 기기에 따라 다름). 입력은 순서대로 처리하며 400ms 지난 명령은 버립니다. 키 등록 시험은 선택한 한 장치에만 적용됩니다. 다른 활성 장치는 계속 동작합니다.",
    carrotHelp: "CarrotCruise는 기존 가속 제한 모드에 진입합니다. 다시 눌러도 해제되지 않으며 크루즈 +로 해제합니다. 실제 가속 제한은 해당 차종의 기존 지원과 CarrotCruiseDecel 설정을 따릅니다.",
    mappingOn: "매핑 켜짐", mappingOff: "매핑 꺼짐", receiving: "입력 수신 중",
    accelCruiseLong: "크루즈 + 길게 (10단위 조절)", decelCruiseLong: "크루즈 − 길게 (10단위 조절)",
    gapAdjustCruiseLong: "갭 길게 (주행 모드 순환)", lfaButton: "LFA 버튼", lfaButtonLong: "LFA 길게 (차선 모드 전환)",
    cancelCruise: "크루즈 취소", cancelLong: "취소 길게 (크루즈·조향 해제)",
    buttonHelp: "크루즈 +/−는 크루즈가 꺼져 있으면 기존 활성화 조건을 거쳐 켜기를 요청합니다. 버튼의 ‘길게’ 동작도 기능 목록에서 선택할 수 있습니다. 예: 리모컨 짧게 누르기 → 크루즈 + 길게. 이 경우 추가로 기다리지 않고 핸들 버튼의 롱 동작을 한 번 실행합니다. LFA와 갭의 동작은 기존 설정을 따릅니다.",
    b1State_idle: "대기", b1State_connecting: "연결 중", b1State_ready: "준비됨", b1State_sending: "전송 중",
    b1State_waiting: "응답 대기", b1State_driver_override: "운전자 조작 우선", b1State_error: "오류", b1State_missing: "미연결",
    keyPrefix: "키", swipePrefix: "스와이프", tapPrefix: "터치",
  },
  en: {
    obdHowTitle: "Connecting the OBD2 dongle",
    obdSteps: "Plug a Bluetooth ELM327 dongle into the OBD port. Close the phone app (the dongle accepts one device at a time).\nStationary with cruise off, press ‘Scan devices (30s)’.\nFind your dongle and press ‘Use as OBD2 dongle’. No pairing is needed. Choosing it turns OBD logging on.\nA dongle that asked your phone for a PIN (usually 1234): press ‘Use as OBD2 dongle (PIN pairing)’ and enter the PIN.\nWhile driving, within a minute the values appear in the black column on the right of the C4 screen. The diagnostic tool is under Tools > OBD diagnostics.\nTo turn OBD off press ‘Not used’; to change dongles press ‘Delete’ and choose the new one.",
    remoteHow: "Bluetooth remote: press ‘Use as Bluetooth remote’; after pairing, the remote settings open.",
    obdUse: "Use as OBD2 dongle", obdPinUse: "Use as OBD2 dongle (PIN pairing)", obdTag: "OBD2 dongle", obdNone: "OBD2 dongle: none selected", obdOff: "Not used", remoteUse: "Use as Bluetooth remote", remoteSettings: "Remote settings",
    forgetConfirm: "Delete this device's saved connection (pairing, remote mapping, OBD2 dongle choice)? It shows up again when you scan, and you can choose it again.", obdHint: "likely ELM327 (FFF0)",
    fwCurrent: "Firmware current", fwUpdating: "Updating firmware", fwVerify: "Awaiting firmware verification",
    b1Register: "Register B1 auto-connect", b1Forget: "Remove B1 auto-connect",
    blinkerLeft: "Turn on left indicator", blinkerRight: "Turn on right indicator",
    blinkRequested: "Indicator request forwarded",
    doubleEnabled: "Enable double click", longEnabled: "Enable long press",
    fastHelp: "With both options off, keys fire once on press. Touch directions fire when identified; touch taps fire on release. Disabled gesture mappings are preserved.",
    blinkHelp: "Controls physical indicators on supported Jetson USB-CAN/B1 vehicles. Rapid opposite inputs keep the latest request until the current sequence ends (up to 3.2 seconds). Automatic turn signals mode 1/2 holds signals started at or below 5 km/h until turn completion; the same button cancels. The stock lever has priority. Existing lane-change settings may react to the actual indicators.",
    title: "Bluetooth connections", close: "Close", scan: "Scan devices (30s)", on: "Enable Bluetooth", off: "Disable Bluetooth",
    help: "Configure while stationary with cruise disengaged. Enabling a mapping captures this device's original touch, keyboard and volume input. Lane changes retain existing speed, blind-spot and steering conditions. Phones can pair; calls, audio and networking are not provided.",
    empty: "Put your device in pairing mode and scan. Disconnect it from its previous phone if needed.",
    pair: "Pair", connect: "Connect", disconnect: "Disconnect", forget: "Forget", paired: "Paired", connected: "Connected",
    profile: "Input profile", generic: "Generic keyboard / HID", enabled: "Use Carrot mapping (capture original HID input)",
    save: "Save mapping", saved: "Saved", test: "Learn / test keys (120s)", stop: "End test", waiting: "Preparing test…",
    testing: "Test mode: no vehicle commands. Press and release a button to see it below. New keys are added to the list automatically.",
    idle: "Waiting for input", blocked: "Setup requires a fresh stationary, disengaged state and the input service.",
    grabbed: "Exclusive HID capture active", inactive: "Waiting for HID capture (check connection and mapping)",
    learnHelp: "Save the input profile and mapping before testing. Press and release each generic HID button during the test to learn it. Save again to apply edited actions. Long-press support on Yiser-J6 depends on the events reported by the remote.",
    none: "No action", accelCruise: "Cruise + (accelCruise)", decelCruise: "Cruise − (decelCruise)", laneLeft: "Lane change left", laneRight: "Lane change right",
    paddleDecel: "Paddle deceleration", gapAdjustCruise: "Cruise gap", up: "Up", down: "Down", left: "Left", right: "Right", center: "Center", "1": "1", "2": "2",
    cancel: "Cancel", confirm: "Confirm", pin: "PIN / passkey", prompt: "Pairing confirmation", display: "Enter the code shown on the other device, or verify the code below.",
    scanning: "Scanning", ready: "Ready", unavailable: "Bluetooth adapter unavailable", noService: "Input service is not running",
    unsaved: "Save your changes", sent: "Vehicle command sent", testEvent: "Test input", ignored: "Command not sent", battery: "Battery",
    single: "Short press", double: "Double click", long: "Long press", carrotCruise: "CarrotCruise (enter acceleration limit)",
    gestures: "Double clicks require releases within 350ms. Assigning a double click delays the short press by 350ms. An assigned Long press fires after holding for 700ms. Cruise +/− (including 10-step actions) then repeat every 500ms; other actions fire once. Release or disconnection stops repetition. After a pedal or steering-wheel button input, cruise disengagement, or 10 seconds, release and press again. Remotes that do not report hold duration cannot distinguish long presses. Test mode recognizes all three gestures on every key.",
    multi: "Use multiple devices with separate mappings (up to 16 saved; simultaneous connections depend on hardware). Commands are processed in order and expire after 400ms. Learning tests only the selected device; other enabled devices continue operating.",
    carrotHelp: "CarrotCruise enters the existing acceleration-limiting mode. Repeating it keeps the mode on; Cruise + exits it. Actual limiting follows existing vehicle support and CarrotCruiseDecel.",
    mappingOn: "Mapping on", mappingOff: "Mapping off", receiving: "Receiving input",
    accelCruiseLong: "Cruise + long (10-step adjustment)", decelCruiseLong: "Cruise − long (10-step adjustment)",
    gapAdjustCruiseLong: "Gap long (cycle driving mode)", lfaButton: "LFA button", lfaButtonLong: "LFA long (toggle lane-line mode)",
    cancelCruise: "Cancel cruise", cancelLong: "Cancel long (cruise and lateral off)",
    buttonHelp: "Cruise +/− request engagement through existing checks when cruise is off. Native long-button actions are separate choices: for example, a short remote press can run Cruise + long once, with no additional hold delay. LFA and gap actions follow existing settings.",
    b1State_idle: "Idle", b1State_connecting: "Connecting", b1State_ready: "Ready", b1State_sending: "Sending",
    b1State_waiting: "Waiting", b1State_driver_override: "Driver override", b1State_error: "Error", b1State_missing: "Missing",
    keyPrefix: "Key", swipePrefix: "Swipe", tapPrefix: "Tap",
  },
};
const OBD_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb";  // ELM327 BLE GATT service (hint only; the user picks the dongle)
const SPP_SERVICE = "00001101-0000-1000-8000-00805f9b34fb";  // classic serial port: a paired PIN dongle (elm327.SPP_UUID)
const DEFAULTS = { up: "accelCruise", down: "decelCruise", left: "laneLeft", right: "laneRight", center: "paddleDecel", "1": "gapAdjustCruise", "2": "none" };
const ACTIONS = REMOTE_ACTIONS;
let dialog, state, selected, draft, timer, devicesSignature, busy = false, promptId, dirty = false, openAfterPair = null, obdAfterPair = null;
const t = (key) => WORDS[typeof LANG !== "undefined" && Object.hasOwn(WORDS, LANG) ? LANG : "zh"][key] || key;
const ZH_CONNECTION_ERRORS = {
  "setup requires fresh stationary and disengaged state": "請先停穩車輛並解除巡航輔助。",
  "Scan for the OBD dongle first": "請先搜尋 OBD2 轉接器。",
  "Scan for a Carrot-B1 service first": "請先搜尋 Carrot-B1。",
  "pair devices before configuring input": "請先完成裝置配對，再設定按鍵。",
  "save the input profile first": "請先儲存輸入類型。",
  "radio operation timed out": "藍牙操作逾時，請稍後再試。",
  "same-origin requests only": "請從這台裝置的 Carrot Web 操作。",
};
const connectionError = (message) => (
  typeof message === "string" && (typeof LANG === "undefined" || LANG === "zh") && Object.hasOwn(ZH_CONNECTION_ERRORS, message)
    ? ZH_CONNECTION_ERRORS[message] : message
);
const actionLabel = (action) => t(action === "cancel" ? "cancelCruise" : action);
const buttonLabel = (base) => {
  if (base.startsWith("key:")) return `${t("keyPrefix")} ${base.slice(4)}`;
  if (base.startsWith("swipe:")) return `${t("swipePrefix")} ${base.slice(6).toUpperCase()}`;
  if (base.startsWith("tap:")) return `${t("tapPrefix")} (${base.slice(4).replace(":", ", ")})`;
  return t(base);
};
const tokenLabel = (token) => { const [base, gesture] = splitGesture(token); return `${buttonLabel(base)} · ${t(gesture)}`; };
const b1StateLabel = (value) => {
  if (!value) return "";
  const [state, ...details] = value.split(" · ");
  const key = `b1State_${state}`, label = t(key);
  return [label === key ? state : label, ...details].join(" · ");
};
let seenEvents = new Set();
const element = (tag, text, className) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (className) e.className = className; return e; };
const part = (id) => dialog.querySelector(`[data-bt="${id}"]`);
const region = (id, tag = "div") => { const e = element(tag); e.dataset.bt = id; return e; };
function howTo() {  // in-app steps: OBD2 dongle, then the one-line remote hint
  const box = element("div"), list = element("ol");
  for (const line of t("obdSteps").split("\n")) list.append(element("li", line));
  const title = element("p"); title.append(element("strong", t("obdHowTitle")));
  box.append(title, list, element("p", t("remoteHow")));
  return box;
}
// appConfirm shows the page-level #appDialog, but this showModal() <dialog> sits in the top layer and would cover it
// (seen on the device 12-09: the confirm stayed hidden behind and the buttons stayed locked). Show it inside for the call.
async function confirmHere(message, title) {
  const box = document.getElementById("appDialog"), home = box?.parentNode, next = box?.nextSibling;
  if (box && dialog?.open) dialog.append(box);
  try { return await appConfirm(message, { title }); }
  finally { if (box && home && box.parentNode !== home) home.insertBefore(box, next); }
}
function button(label, action, mutation = true) {
  const e = element("button", t(label), "btn"); e.type = "button";
  if (mutation) e.dataset.mutation = "true";
  e.onclick = mutation ? () => run(action) : action; return e;
}
async function api(operation, data) {
  const response = await fetch(`/api/bluetooth${operation ? `/${operation}` : ""}`, operation ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data || {}),
  } : { cache: "no-store" });
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}
async function run(action) {
  if (busy) return;
  busy = true; lock(); part("error").textContent = "";
  try { await action(); await refresh(); } catch (error) { part("error").textContent = connectionError(error.message); }
  finally { busy = false; lock(); }
}
function lock() {
  dialog?.querySelectorAll('[data-mutation="true"]').forEach(e => { e.disabled = busy || !state?.runtime?.stationary || e.dataset.gestureDisabled === "true"; });
}
function selectDevice(device) {
  if (dirty) { part("error").textContent = t("unsaved"); return; }
  selected = device.address;
  const stored = state.config.devices[selected];
  draft = stored ? structuredClone(stored) : { name: device.name, profile: /yiser-j6/i.test(device.name) ? "yiser-j6" : "generic", enabled: false, mapping: {}, gestures: { double: false, long: false } };
  if (!stored && draft.profile === "yiser-j6") draft.mapping = { ...DEFAULTS };
  draft.gestures = { ...gestureOptions(draft) };
  dirty = false;
  seenEvents = new Set((state.runtime.recent_events || []).map(e => e.id)); renderEditor();
}
function renderEditor() {
  const editor = part("editor"); editor.replaceChildren(); if (!draft) return;
  editor.append(element("h3", `${draft.name || selected} · ${selected}`));
  const label = element("label", t("profile")), select = element("select");
  for (const [value, text] of [["yiser-j6", "Yiser-J6"], ["generic", t("generic")]]) { const option = element("option", text); option.value = value; select.append(option); }
  select.value = draft.profile; select.dataset.mutation = "true";
  select.onchange = () => { draft.profile = select.value; draft.mapping = select.value === "yiser-j6" ? { ...DEFAULTS } : {}; dirty = true; renderEditor(); };
  label.append(select); editor.append(label);
  const enabledLabel = element("label"), enabled = element("input"); enabled.type = "checkbox"; enabled.checked = draft.enabled; enabled.dataset.mutation = "true";
  enabled.onchange = () => { draft.enabled = enabled.checked; dirty = true; }; enabledLabel.append(enabled, document.createTextNode(t("enabled"))); editor.append(enabledLabel);
  for (const kind of ["double", "long"]) {
    const label = element("label"), toggle = element("input");
    toggle.type = "checkbox"; toggle.checked = draft.gestures[kind]; toggle.dataset.mutation = "true";
    toggle.onchange = () => { draft.gestures[kind] = toggle.checked; dirty = true; renderMappings(); };
    label.append(toggle, document.createTextNode(t(`${kind}Enabled`))); editor.append(label);
  }
  editor.append(element("p", t("fastHelp")), element("p", t("blinkHelp")));
  const rows = region("mapping"); editor.append(rows); renderMappings();
  const actions = element("div", null, "bt-actions");
  actions.append(button("save", async () => {
    await api("device-config", { address: selected, device: draft });
    dirty = false; part("notice").textContent = t("saved");
  }), button("test", async () => {
    if (dirty || !state.config.devices[selected]) throw new Error(t("unsaved"));
    seenEvents = new Set((state.runtime.recent_events || []).map(e => e.id));
    await api("learn", { address: selected, enabled: true }); part("notice").textContent = t("waiting");
  }), button("stop", async () => { await api("learn", { address: selected, enabled: false }); }));
  editor.append(actions, element("p", t("learnHelp")), element("p", t("gestures")), element("p", t("buttonHelp")), element("p", t("carrotHelp")), region("notice"), region("capture"), region("event", "output")); lock();
}
function renderMappings() {
  const rows = part("mapping"); rows.replaceChildren();
  for (const base of mappingButtons(draft.mapping)) {
    const row = element("fieldset", null, "bt-mapping-row"); row.append(element("legend", buttonLabel(base)));
    for (const gesture of ["single", "double", "long"]) {
      const token = gestureToken(base, gesture), label = element("label", t(gesture)), select = element("select"); select.dataset.mutation = "true";
      select.dataset.gestureDisabled = String(gesture !== "single" && !draft.gestures[gesture]);
      select.setAttribute("aria-label", tokenLabel(token));
      for (const value of ACTIONS) { const option = element("option", actionLabel(value)); option.value = value; select.append(option); }
      select.value = draft.mapping[token] || "none"; select.onchange = () => { draft.mapping[token] = select.value; dirty = true; };
      label.append(select); row.append(label);
    }
    rows.append(row);
  }
  lock();
}
function renderDevices() {
  const devices = [...state.devices].sort((a, b) => Number(b.paired) - Number(a.paired) || a.address.localeCompare(b.address));
  const signature = JSON.stringify(devices.map(({ address, name, paired, connected, battery, uuids }) => ({ address, name, paired, connected, battery, uuids, enrolled: state.b1?.address, obd: state.obd?.address,
    enabled: state.config.devices[address]?.enabled, grabbed: state.runtime.grabbed?.includes(address) })));
  if (signature === devicesSignature) return;
  devicesSignature = signature;
  const list = part("devices"); list.replaceChildren();
  if (!state.devices.length) list.append(element("p", t("empty")));
  for (const device of devices) {
    const card = element("div", null, "bt-device"), name = element("strong", device.name || device.address);
    const isObd = state.obd?.address === device.address;
    const meta = [device.address, device.connected ? t("connected") : device.paired ? t("paired") : "", device.battery != null ? `${t("battery")} ${device.battery}%` : "",
      isObd ? t("obdTag") : device.uuids?.includes(OBD_SERVICE) ? t("obdHint") : ""].filter(Boolean);
    card.append(name, element("div", meta.join(" · ")));
    if (state.config.devices[device.address]) card.append(element("div", `${t(state.config.devices[device.address].enabled ? "mappingOn" : "mappingOff")}${state.runtime.grabbed?.includes(device.address) ? ` · ${t("receiving")}` : ""}`));
    const actions = element("div", null, "bt-actions");
    if (device.name === "Carrot-B1" && device.uuids?.includes("db340a90-804c-4ead-af37-8a0e6af754a1")) {
      if (state.b1?.address !== device.address) actions.append(button("b1Register", async () => {
        await api("b1-register", { address: device.address });
      }));
    } else {
      // One device, one use: a Bluetooth remote (BlueZ pairing, then the input mapping) or the OBD2 dongle
      // (obdd connects only to the picked MAC, ObdBleAddress; BLE GATT needs no pairing, a classic PIN dongle is paired
      // here first and then picked: obd/elm327.py BleLink._classic, user 12-10).
      // Delete = forget the saved connection, like a saved Wi-Fi network: pairing, remote mapping and the OBD2 pick.
      // The device is not hidden; a new scan lists it again.
      const forget = button("forget", async () => {
        if (!await confirmHere(t("forgetConfirm"), device.name || device.address)) return;
        await api("forget", { address: device.address });
        if (selected === device.address) { selected = draft = null; dirty = false; renderEditor(); }
      });
      if (isObd) {  // obdd reconnects to a picked dongle by itself: "Not used" (or Delete) clears the pick and turns OBD off
        if (!device.paired) actions.append(button("obdPinUse", async () => { openAfterPair = null; await api("pair", { address: device.address }); obdAfterPair = device.address; }));  // picked with the plain button by mistake
        actions.append(button("obdOff", () => api("obd-forget")), forget);
      }
      else if (!device.paired) {
        actions.append(button("remoteUse", async () => { obdAfterPair = null; await api("pair", { address: device.address }); openAfterPair = device.address; }),
          button("obdUse", () => api("obd-select", { address: device.address })),
          button("obdPinUse", async () => { openAfterPair = null; await api("pair", { address: device.address }); obdAfterPair = device.address; }));
      } else {
        actions.append(button(device.connected ? "disconnect" : "connect", () => api(device.connected ? "disconnect" : "connect", { address: device.address })),
          button("remoteSettings", () => selectDevice(device), false), forget);
        if (device.uuids?.includes(SPP_SERVICE)) actions.insertBefore(button("obdUse", () => api("obd-select", { address: device.address })), forget);
      }
    }
    card.append(actions); list.append(card);
  }
}
function renderPrompt() {
  const prompt = state.prompt;
  if ((prompt?.id || null) === promptId) return;
  promptId = prompt?.id || null; const box = part("prompt"); box.replaceChildren();
  if (!prompt) return;
  box.append(element("h3", t("prompt")), element("p", t("display")), element("strong", prompt.value));
  let input;
  if (["RequestPinCode", "RequestPasskey"].includes(prompt.kind)) {
    input = element("input"); input.placeholder = t("pin"); input.setAttribute("aria-label", t("pin")); input.maxLength = prompt.kind === "RequestPasskey" ? 6 : 16; box.append(input);
  }
  if (!prompt.kind.startsWith("Display")) box.append(button("confirm", () => api("answer", { id: prompt.id, value: input ? input.value : true })));
  box.append(button("cancel", () => api("cancel")));
}
async function refresh() {
  if (!dialog?.open) return;
  state = await api();
  part("status").textContent = !state.runtime.stationary ? t("blocked") : state.available ? (state.adapters.some(a => a.discovering) ? t("scanning") : t("ready")) : t("unavailable");
  part("radio").textContent = t(state.radioEnabled ? "off" : "on");
  part("service").textContent = [state.error, !state.runtime.alive && t("noService"), ...Object.values(state.runtime.errors || {}), state.pair?.error].filter(Boolean).map(connectionError).join(" · ");
  const firmwareLabel = { current: "fwCurrent", updating: "fwUpdating", "waiting for reboot": "fwVerify", "waiting for build identity": "fwVerify" }[state.b1?.firmware];
  part("b1Status").textContent = state.b1?.address ? ["Carrot-B1", state.b1.address, b1StateLabel(state.b1.state), firmwareLabel && t(firmwareLabel)].filter(Boolean).join(" · ") : "";
  part("b1Forget").hidden = !state.b1?.address;
  const obd = state.devices.find(d => d.address === state.obd?.address);
  part("obdStatus").textContent = state.obd?.address ? `${t("obdTag")}: ${[obd?.name, state.obd.address].filter(Boolean).join(" · ")}` : t("obdNone");
  renderDevices(); renderPrompt();
  const paired = openAfterPair && state.devices.find(d => d.address === openAfterPair && d.paired);
  if (paired && !dirty) { openAfterPair = null; selectDevice(paired); }  // "Use as Bluetooth remote": pairing done -> remote settings
  // PIN pairing done -> OBD2 pick. Wait for the Pair reply (pair.state 'paired'), not the device's Paired flag: BlueZ
  // sets Paired before its SDP browse fills UUIDs, and obdd needs the serial port UUID to pick RFCOMM (review 12-10).
  const pin = obdAfterPair && state.pair?.address === obdAfterPair ? state.pair.state : null;
  if (pin === "cancelled" || pin === "error") obdAfterPair = null;  // never pick it later on a remote pairing
  else if (pin === "paired") { const mac = obdAfterPair; obdAfterPair = null; await api("obd-select", { address: mac }); }
  const learning = state.runtime.learning;
  if (draft) {
    part("capture").textContent = (state.runtime.grabbed || []).includes(selected) ? t("grabbed") : t("inactive");
    part("notice").textContent = learning?.address === selected ? `${t("testing")} (${Math.max(0, Math.ceil(learning.until - state.runtime.time))}s)` : dirty ? t("unsaved") : "";
    const events = state.runtime.recent_events || (state.runtime.last_event ? [state.runtime.last_event] : []);
    const fresh = events.filter(e => e.address === selected && !seenEvents.has(e.id));
    for (const event of fresh) {
      seenEvents.add(event.id);
      const sentLabel = ["blinkerLeft", "blinkerRight"].includes(event.action) ? "blinkRequested" : "sent";
      part("event").textContent = `${tokenLabel(event.button)} → ${actionLabel(event.action)} · ${t(event.reason === "test" ? "testEvent" : event.emitted ? sentLabel : "ignored")}`;
    }
    if (learning?.address === selected && learnEvents(draft.mapping, fresh)) { dirty = true; renderMappings(); }
    if (seenEvents.size > 256) seenEvents = new Set(events.map(e => e.id));
  }
  lock();
}
function open() {
  if (dialog?.open) return;
  dialog?.remove(); state = selected = draft = promptId = devicesSignature = openAfterPair = obdAfterPair = null; dirty = false; seenEvents = new Set();
  dialog = element("dialog", null, "carrot-bt-dialog"); dialog.setAttribute("aria-label", t("title"));
  const header = element("div", null, "bt-actions"); header.append(element("h2", t("title")), button("close", () => dialog.close(), false));
  const actions = element("div", null, "bt-actions"), radio = button("on", () => api("radio", { enabled: !state.radioEnabled })); radio.dataset.bt = "radio";
  const b1Forget = button("b1Forget", () => api("b1-forget"));
  b1Forget.dataset.bt = "b1Forget"; b1Forget.hidden = true;
  actions.append(b1Forget, radio, button("scan", () => api("scan")), button("cancel", () => api("cancel")));
  dialog.append(header, element("p", t("help")), element("p", t("multi")), howTo(), region("status"), region("service"), region("b1Status"), region("obdStatus"), region("error"), actions, region("prompt"), region("devices"), region("editor"));
  part("error").setAttribute("role", "alert"); part("status").setAttribute("role", "status");
  dialog.addEventListener("close", () => { clearTimeout(timer); /* Test expiry is explicit; closing never silently re-enables commands. */ });
  document.body.append(dialog); dialog.showModal(); lock();
  let pollFailed = false;
  const poll = async () => {
    try { await refresh(); if (pollFailed) part("error").textContent = ""; pollFailed = false; }
    catch (error) { pollFailed = true; part("error").textContent = connectionError(error.message); }
    finally { if (dialog.open) timer = setTimeout(poll, 250); }
  }; poll();
}
globalThis.CarrotBluetooth = {
  init() {
    const syncButton = () => {
      const button = document.getElementById("btnToolsBluetooth");
      if (button) {
        button.textContent = t("title");
        button.onclick = open;
      }
    };
    syncButton();
    if (!globalThis.__carrotBluetoothLangBound) {
      globalThis.__carrotBluetoothLangBound = true;
      window.addEventListener("carrot:languagechange", syncButton);
    }
  },
};
