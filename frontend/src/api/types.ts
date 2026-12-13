// Shapes the backend returns. Keep in step with backend/app/services/views.py.

export type Level = 'critical' | 'risk' | 'watch' | 'ok' | 'empty'
export type Severity = 'critical' | 'risk' | 'watch'

export interface RoomNav {
  id: string
  name: string
  kind: string
  caption: string | null
  label_xy: number[] | null
  tank_count: number
  worst_level: Level
}

export interface Shell {
  seeded: boolean
  hatchery: { name: string; species: string | null }
  user: { name: string; initials: string; role: string }
  is_example: boolean
  rooms: RoomNav[]
  decisions_waiting: number
  settings: { bucket_l: number; concentration: number }
}

export interface TankGeom { cx: number; cy: number; r: number; x: number; y: number; w: number; h: number }

export interface TankSummary {
  id: string
  shape: 'circle' | 'rect'
  geom: TankGeom | null  // null: added in Setup, not drawn on the plan
  room_id: string
  room_name: string
  room_kind: string
  line_id: string | null
  line_name: string | null
  line_text: string
  line_alert: boolean
  status: string
  volume_l: number
  level: Level
  level_label: string
  pattern: string | null
  title: string
  chip: string
  reason: string
  batch_id: number | null
  batch_code: string | null
  day: number | null
  stage: string | null
  sub_text: string
  age_text: string
  live_est: number | null
  live_text: string
  survival: number | null
  survival_text: string
  last_check_at: string | null
  last_check_text: string
  latest_check_id: number | null
  forecast: string
}

export interface Chip {
  id: string
  level: Level
  level_label: string
  chip: string
  reason: string
}

export interface LineWater {
  temp_c: number | null
  salinity_ppt: number | null
  ph: number | null
  omega_arag: number | null
  do_mgl: number | null
  at: string
  when_text: string
}

export interface LineView {
  id: string
  name: string
  number: string
  card_xy: number[] | null
  omega: number | null
  ph: number | null
  reading_text: string
  water: LineWater | null
  alert: boolean
  since_text: string | null
  tank_ids: string[]
}

export interface HistoryCell {
  date: string
  date_text: string
  level: Level | null
  label: string
  change: string
}

export interface HistoryRow {
  tank_id: string
  level: Level
  cells: HistoryCell[]
}

export interface HistoryDay {
  date: string
  num: string
  sub: string
  is_today: boolean
}

export interface YieldChip {
  id: string
  chip: string
  title: string
}

export interface Floor extends Shell {
  now: string
  headline: string
  summary: string
  act_now: Chip[]
  act_label: string
  monitor: Chip[]
  monitor_label: string
  metrics: {
    larvae_total: number
    larvae_value: string
    larvae_unit: string
    tanks_running: number
    tanks_total: number
    avg_survival: number | null
    decisions_waiting: number
    next_check: { tank_id: string; text: string; overdue: boolean } | null
  }
  tanks: TankSummary[]
  lines: LineView[]
  history: { days: HistoryDay[]; rows: HistoryRow[] }
  default_tank: string | null
  advisor: {
    n_risks: number
    n_yield: number
    next_step: { title: string; card_id: string } | null
    yield_label: string
    yield_chips: YieldChip[]
  }
}

export type LarvaClass = 'live' | 'abnormal' | 'dead' | 'ignore'

export interface ClaudeOpinion {
  cls: 'live' | 'abnormal' | 'dead' | 'not_larva'
  confidence: 'low' | 'medium' | 'high'
  reason: string
  decided?: 'accepted' | 'kept'
}

export interface Detection {
  id: number
  cx: number
  cy: number
  contour: [number, number][]
  length_px: number
  length_um: number | null
  area_px: number
  solidity: number
  defect: number
  hollowness: number
  gut: number | null
  interior: number
  cls: LarvaClass
  auto_cls: LarvaClass
  unsure: boolean
  unsure_reason: string | null
  clump_n: number
  touches_edge: boolean
  source: 'auto' | 'corrected' | 'manual'
  claude: ClaudeOpinion | null
}

export interface PhotoView {
  id: number
  check_id: number
  url: string
  width: number
  height: number
  um_per_px: number | null
  calibration: 'grid' | 'preset' | 'manual' | 'none'
  grid_spacing_px: number | null
  volume_ml: number | null
  engine_version: string | null
  synthetic: boolean
  source_name: string | null
  detections: Detection[]
}

export interface ConditionRow {
  key: string
  label: string
  now: string
  cmp: string
  severity: Severity | 'context' | null
}

export interface Dose {
  buffer: string
  label: string
  per_1000l_text: string
  per_1000l_g: number
  total_text: string | null
  effect_text: string
  note: string
  options: { key: string; label: string }[]
}

export interface DecisionView {
  id: number | null // null: a suggestion nobody has answered yet
  scope: 'tank' | 'line'
  tank_id: string | null
  line_id: string | null
  check_id: number | null
  action: string
  title: string
  cta: string
  done_text: string
  status: 'pending' | 'approved' | 'dismissed'
  created_at: string | null
  decided_at: string | null
  decided_by: string | null
  decided_text: string | null
  note: string | null
  is_example: boolean
  how: string | null
  dose: Dose | null
}

export interface CheckRow {
  id: number
  tank_id: string
  batch_id: number
  batch_code: string | null
  sampled_at: string
  when_text: string
  day: number
  source: string
  n_live: number
  n_abnormal: number
  n_dead: number
  n_counted: number
  live_est: number | null
  live_text: string
  survival: number | null
  survival_text: string
  mean_len_um: number | null
  length_text: string
  growth_um_day: number | null
  growth_text: string
  pct_dead: number | null
  dead_text: string
  pct_abnormal: number | null
  abnormal_text: string
  gut: number | null
  gut_text: string
  omega_arag: number | null
  omega_text: string
  ph: number | null
  ph_text: string
  temp_c: number | null
  temp_text: string
  level: Level
  level_label: string
  pattern: string | null
  severities: Record<string, Severity>
  n_photos: number
  is_example: boolean
  room_id?: string
  room_name?: string
}

export interface SeriesPoint {
  day: number
  day_label: string
  check_id: number | null
  survival: number | null
  length_um: number | null
  pct_dead: number | null
  pct_abnormal: number | null
  omega: number | null
  ph: number | null
  temp_c: number | null
  level: Level
}

export interface TankDetail extends TankSummary {
  batch: { id: number; code: string; spawn_date: string; stocked: number; stocked_text: string; status: string } | null
  latest_check: {
    id: number
    sampled_at: string
    when_text: string
    n_live: number
    n_abnormal: number
    n_dead: number
    n_counted: number
    photo: PhotoView | null
    n_photos: number
    hist: number[] | null
  } | null
  condition: ConditionRow[]
  signals: { key: string; severity: Severity; value: number; prev: number | null; kind: string }[]
  growth_um_day: number | null
  loss_per_day: number | null
  rules_version: string | null
  series: { points: SeriesPoint[] }
  expected_growth_um_day: number
  chart_guides: { dead_watch: number; dead_critical: number; omega_target: number }
  actions: DecisionView[]
  suggestions: DecisionView[]
  actions_left: number
  checks: CheckRow[]
  decision_history: DecisionView[]
  past_batches: { id: number; code: string; spawn_date: string; stocked: number; status: string; outcome: string | null; closed_on: string | null; closed_text: string | null }[]
  line_water: LineWater | null
}

export interface Summary {
  n_live: number
  n_abnormal: number
  n_dead: number
  n_unsure: number
  n_ignored: number
  pct_dead: number
  pct_abnormal: number
  mean_len_um: number | null
  sd_len_um: number | null
  cv: number | null
  hist: number[] | null
  stage: string | null
  gut: number | null
  count_for_estimate: number
}

export interface Estimate {
  live_est: number | null
  survival: number | null
  stocked: number | null
  over_stocked: boolean
}

export interface AnalysisResult {
  token: string
  url: string
  filename: string | null
  synthetic: boolean
  source_name: string | null
  width: number
  height: number
  um_per_px: number | null
  calibration: PhotoView['calibration']
  grid_spacing_px: number | null
  photo_volume_ml: number | null
  detections: Detection[]
  engine_version: string
  ms: number
}

export interface MicroscopePreset {
  name: string
  um_per_px: number
}

export interface HatcherySettings {
  show_doses: boolean
  show_pathogen_patterns: boolean
  grid_square_um: number
  chamber_depth_mm: number
  microscope_presets: MicroscopePreset[]
}

export interface SampleSlide {
  name: string
  label: string
  note: string
  url: string
}

export interface SaveResult {
  check_id: number
  tank_id: string
  level: Level
  pattern: string | null
  new_decisions: { id: number; action: string; scope: string; tank_id: string | null; line_id: string | null }[]
  message: string
  duplicate: boolean
}

export interface WaterReadings {
  temp_c: number | null
  salinity_ppt: number | null
  ph: number | null
  omega_arag: number | null
  do_mgl: number | null
}

export interface CheckDetail extends CheckRow {
  room_name: string
  line_id: string | null
  line_name: string | null
  stocked: number
  stocked_text: string
  bucket_l: number | null
  concentration: number | null
  photo_volume_ml: number | null
  water: WaterReadings
  notes: string | null
  created_by: string | null
  engine_version: string | null
  rules_version: string | null
  summary: Summary
  previous_hist: number[] | null
  snapshot: {
    level: Level
    level_label: string
    pattern: string | null
    title: string
    forecast: string
    condition: ConditionRow[]
    growth_um_day: number | null
    loss_per_day: number | null
    survival: number | null
  }
  photos: PhotoView[]
  created_text: string
}

// The Advisor (backend/app/api/advisor.py)

export interface Tile {
  key: string
  label: string
  tank_id: string
  points: [number, number][]
  point_texts: string[]
  now_text: string
  target_text: string
  severity: Severity | null
  guide: number | null
  summary: string
}

export interface RiskCard {
  id: string
  level: Level
  title: string
  tank_ids: string[]
  line_id: string | null
  at_stake: number
  at_stake_text: string
  forecast: string
  why: string
  source: string | null
  tiles: Tile[]
  outlook: string | null
  steps: DecisionView[]
  steps_left: number
}

export interface YieldCard {
  id: string
  kind: string
  title: string
  chip: string
  tank_ids: string[]
  why: string
  source: string | null
  stat_text: string
  stat_label: string
  gain: number
  tiles: Tile[]
  steps: DecisionView[]
  steps_left: number
}

export interface ForecastRow {
  tank_id: string
  level: Level
  stage: string | null
  day: number | null
  live: number
  live_text: string
  when_text: string
  on_course: number
  on_course_text: string
  possible: number
  possible_text: string
  gain: number
  gain_text: string
}

export interface Forecast {
  pace: { tank_id: string; loss_pct_per_day: number } | null
  rows: ForecastRow[]
  on_course: number
  on_course_text: string
  possible: number
  possible_text: string
  gain_text: string
}

export interface VerifiedEvidence {
  tank_id: string
  label: string
  value_text: string
  when_text: string
}

export interface InsightCard {
  kind: 'crash_risk' | 'yield'
  title: string
  tank_ids: string[]
  body: string
  suggestion: string
  confidence: 'low' | 'medium' | 'high'
  evidence: VerifiedEvidence[]
  step: DecisionView
}

export interface Priority {
  ref: string
  action: string
  why: string
}

export interface StoredAnalysis {
  headline: string
  brief: string
  do_first: Priority[]
  insights: InsightCard[]
  dropped: number
  model: string
  when_text: string
}

export interface PlantView {
  buffer: string
  disinfectant: string
  buffers: { key: string; label: string }[]
  disinfectants: { key: string; label: string }[]
}

export interface AdvisorPage {
  seeded: boolean
  now: string
  headline: string
  totals: {
    at_risk: number
    at_risk_text: string
    total_live_text: string
    on_course_text: string
    possible_text: string
    gain_text: string
    steps_waiting: number
  }
  risks: RiskCard[]
  opportunities: YieldCard[]
  forecast: Forecast
  plant: PlantView
  questions: string[]
  pending_decisions: number
  analysis: StoredAnalysis | null
  analysis_fresh: boolean
  analysis_running: boolean
  reading_text: string
  claude: { enabled: boolean; model: string; used_today: number; limit: number }
}

/** One update from a running analysis. While it runs, `analysis` is whatever has been written so far. */
export interface AnalysisProgress {
  status: 'starting' | 'reading' | 'writing' | 'done' | 'failed'
  looking_at: string[]
  analysis: Partial<Pick<StoredAnalysis, 'headline' | 'brief'>> & { do_first?: Partial<Priority>[] } | null
  done: boolean
  error: string | null
  model: string
  cached?: boolean
}

export interface SetupHatchery {
  name: string
  user_name: string
  user_initials: string
  user_role: string
  is_example: boolean
}

export interface SetupRoom {
  id: string
  name: string
  kind: 'larval' | 'setting'
  caption: string | null
  tank_ids: string[]
  delete_blocker: string | null
}

export interface SetupLine {
  id: string
  name: string
  tank_ids: string[]
  delete_blocker: string | null
}

export interface SetupTank {
  id: string
  room_id: string
  line_id: string | null
  volume_l: number
  status: string
  on_plan: boolean
  is_example: boolean
  delete_blocker: string | null
}

export interface Consent {
  on: boolean
  text: string
  text_version: string
  status_text: string
  agreed_by: string | null
  agreed_at: string | null
  agreed_version: string | null
  withdrawn_by: string | null
  withdrawn_at: string | null
}

export interface SetupView {
  hatchery: SetupHatchery | null
  rooms: SetupRoom[]
  lines: SetupLine[]
  tanks: SetupTank[]
  consent: Consent
}

export interface WaterLogColumn {
  header: string
  field: string | null  // null: ignored
  label: string | null
  note: string | null
}

export interface WaterLogProblem {
  row: number
  column: string | null
  message: string
  kind: 'skipped' | 'left_out' | 'note'
}

export interface WaterLogValues {
  temp_c: number | null
  salinity_ppt: number | null
  ph: number | null
  omega_arag: number | null
  do_mgl: number | null
  alkalinity_umol_kg: number | null
  extra: Record<string, number>
}

export interface WaterLogRow extends WaterLogValues {
  row: number
  tank_id: string | null
  line_id: string | null
  place_text: string
  measured_at: string
  duplicate: boolean
}

export interface WaterLogSummary {
  rows_read: number
  rows_ready: number
  rows_skipped: number
  duplicates: number
  cells_left_out: number
  problems: WaterLogProblem[]
  more_problems: number
  notes: string[]
}

export type DateOrder = 'mdy' | 'dmy' | 'ymd'

/** How an import read its file. */
export interface SheetSource {
  kind: 'csv' | 'xlsx'
  sheet: string | null
  sheets: string[]  // every sheet in a workbook, to choose another
  delimiter: string | null  // "commas", "semicolons" or "tabs"
  encoding: string | null
  header_rows: number[]
  units_row: number | null
}

export interface SheetReading {
  source: SheetSource
  date_order: DateOrder
  date_order_how: 'chosen' | 'detected' | 'assumed' | 'not_needed'
  date_order_note: string | null
}

export interface WaterLogPreview extends WaterLogSummary, SheetReading {
  columns: WaterLogColumn[]
  rows: WaterLogRow[]
}

export interface WaterLogImportResult extends WaterLogSummary {
  import_id: number | null
  rows_saved: number
}

export interface WaterImport {
  id: number
  filename: string
  imported_at: string
  when_text: string
  imported_by: string | null
  rows_read: number
  rows_saved: number
  rows_skipped: number
}

export interface WaterReadingView extends WaterLogValues {
  id: number
  tank_id: string | null
  line_id: string | null
  place_text: string
  measured_at: string
  when_text: string
  source: 'csv' | 'manual'
  import_id: number | null
  created_by: string | null
  is_example: boolean
  duplicate?: boolean
}

// ---------------------------------------------------------------- run records

export type RunResult = 'good' | 'poor' | 'crashed'

export interface RunView {
  id: number
  code: string
  tank_id: string
  line_id: string | null
  species: string
  spawn_date: string
  spawn_text: string
  closed_on: string | null
  closed_text: string | null
  status: 'active' | 'closed'
  outcome: string | null
  result: RunResult | null
  result_from: 'record' | 'outcome' | null
  broodstock_source: string | null
  stocked: number | null
  set_count: number | null
  crash_day: number | null
  extra: Record<string, number | string>
  note: string | null
  signs: RunSigns
  n_checks: number
  imported: boolean
  is_example: boolean
}

/** Microscope signs as staff wrote them down. null: not recorded. */
export interface RunSigns {
  feeding_stopped_day: number | null
  stalled_development: boolean | null
  stalled_day: number | null
  gutballs_seen: boolean | null
  gutballs_day: number | null
}

export interface AlgaeFeedView {
  id: number
  fed_on: string | null
  species_or_strain: string
  culture_batch: string | null
  amount: string | null
  lipid_pct: number | null
  protein_pct: number | null
  carb_pct: number | null
  note: string | null
  created_by: string | null
}

export interface LabResultView {
  id: number
  sampled_on: string
  test: string
  result: string
  lab: string | null
  note: string | null
  created_by: string | null
  test_kind: 'vibrio' | 'tcbs' | 'total' | 'other'
  test_kind_label: string
  count: number | null
  count_unit: string | null
  count_bound: '<' | '>' | null
  count_flag: 'tntc' | null
  count_text: string | null
}

export interface RunDetail extends RunView {
  water: {
    factors: Record<string, number>
    rows: { key: string; label: string; value: number }[]
    first: Record<string, number>
    first_rows: { key: string; label: string; value: number }[]
    first_readings: number
    readings: number
    window: [string, string] | null
    note: string | null
  }
  checks: {
    id: number
    sampled_at: string
    day: number
    pct_dead: number | null
    pct_abnormal: number | null
    mean_len_um: number | null
    gut: number | null
    live_est: number | null
    level: Level | null
  }[]
  algae: AlgaeFeedView[]
  labs: LabResultView[]
}

export interface RunSheetRow {
  row: number
  code: string
  tank_id: string
  new_tank: boolean
  spawn_date: string
  end_date: string | null
  result: RunResult
  outcome: string | null
  broodstock: string | null
  stocked: number | null
  set_count: number | null
  crash_day: number | null
  algae: string | null
  extra: Record<string, number | string>
  labs: { test: string; result: string }[]
  algae_pct: Partial<Record<'lipid_pct' | 'protein_pct' | 'carb_pct', number>>
  signs: Partial<RunSigns>
  duplicate: boolean
}

export interface RunSheetSummary {
  rows_read: number
  rows_ready: number
  rows_skipped: number
  duplicates: number
  cells_left_out: number
  tanks_to_create: string[]
  problems: WaterLogProblem[]
  more_problems: number
  notes: string[]
}

export interface RunSheetPreview extends RunSheetSummary, SheetReading {
  columns: WaterLogColumn[]
  rows: RunSheetRow[]
}

export interface RunSheetImportResult extends RunSheetSummary {
  import_id: number | null
  rows_saved: number
}

export interface RunImport extends WaterImport {
  created_tanks: string[]
}

export type Evidence = 'clear' | 'some' | 'slight' | 'none' | 'too_little_data' | 'no_variation'

export interface CompareFactor {
  key: string
  label: string
  kind: 'number' | 'category'
  source: string
  group: string
  n_good: number
  n_bad: number
  evidence: Evidence
  evidence_label: string
  sentence: string
  p_value: number | null
  method: string | null
  median_good: number | null
  median_bad: number | null
  difference: number | null
  median_good_text: string | null
  median_bad_text: string | null
  difference_text: string | null
  rows: { value: string; good: number; bad: number; share_bad: number }[]
}

export interface RunComparison {
  n_runs: number
  n_good: number
  n_poor: number
  n_crashed: number
  n_bad: number
  enough_runs: boolean
  notes: string[]
  groups: { key: string; label: string }[]
  factors: CompareFactor[]
  min_runs: number
  min_per_group: number
}
