export type Athlete = {
  id: number;
  email: string | null;
  display_name: string | null;
  is_guest?: boolean;
};

export type FitnessProfile = {
  height_cm: number | null;
  birth_year: number | null;
  sex: "male" | "female" | "other";
  activity_level: "sedentary" | "light" | "moderate" | "high";
  goal: "lose_fat" | "maintain" | "build_muscle";
  target_weight_kg: number | null;
  weekly_training_days: number;
  dietary_preference: string | null;
  consent_health: boolean;
  consent_at: string | null;
};

export type PlanExercise = { slug: string; name: string; sets: number; reps: string; muscle_group?: string };
export type PlanDay = { day_index: number; title: string; focus: string; exercises: PlanExercise[] };
export type Plan = { id: number; name: string; goal: string; days_per_week: number; days: PlanDay[] };

export type Exercise = {
  slug: string;
  name: string;
  muscle_group: string;
  equipment: string;
  difficulty: number;
  instructions: string;
  common_mistakes: string | null;
  video_url: string | null;
};

export type SessionRow = {
  id: number;
  title: string;
  performed_at: string;
  duration_min: number | null;
  rpe: number | null;
  status: string;
};

export type SetRow = {
  id: number;
  exercise_slug: string;
  exercise_name: string;
  set_no: number;
  weight_kg: number | null;
  reps: number | null;
  rpe: number | null;
};

export type DayNutrition = {
  date: string;
  meals: { id: number; meal_type: string; title: string; source: string; kcal: number; protein_g: number; carbs_g: number; fat_g: number }[];
  totals: { kcal: number; protein_g: number; carbs_g: number; fat_g: number };
  target: { kcal: number; protein_g: number; carbs_g: number; fat_g: number; basis: { explain?: string } };
  remaining: { kcal: number; protein_g: number };
};

export type Measurement = {
  id: number;
  measured_at: string;
  weight_kg: number | null;
  body_fat_pct: number | null;
  waist_cm: number | null;
  chest_cm: number | null;
  hip_cm: number | null;
  note: string | null;
};

export type WeeklyReview = {
  week_start: string;
  week_end: string;
  training: { sessions: number; minutes: number; volume_kg: number };
  nutrition: { days_logged: number; avg_deviation_kcal: number | null };
  body: { weight_change_kg: number | null };
  advice: string[];
};

export type Food = { slug: string; name: string; kcal: number; protein_g: number; carbs_g: number; fat_g: number };

export type ShareToken = { id: number; label: string; scope: string; created_at: string; last_used_at: string | null; revoked: boolean };

export type Overview = {
  profile: FitnessProfile | null;
  active_plan: Plan | null;
  latest_weight_kg: number | null;
  today: DayNutrition | null;
  billing_enabled: boolean;
  message: string;
};

export type SessionSet = {
  id: number;
  exercise_slug: string;
  exercise_name: string;
  set_no: number;
  weight_kg: number | null;
  reps: number | null;
  rpe: number | null;
};

export type SessionDetail = {
  id: number;
  title: string;
  performed_at: string;
  duration_min: number | null;
  rpe: number | null;
  status: string;
  notes: string | null;
  sets: SessionSet[];
  volume_kg?: number;
};

export type CapabilityReport = {
  ai_food_vision: { available: boolean; provider: string | null; note: string };
  pose_analysis: { available: boolean; note: string };
  apple_health: { available: boolean; mode: string; note: string };
};

export type RecognizeItem = {
  name: string;
  matched_name: string | null;
  slug: string | null;
  grams: number | null;
  confidence: number | null;
  in_library: boolean;
};

export type RecognizeResult = {
  image_name: string;
  items: RecognizeItem[];
  requires_confirmation: boolean;
  note: string;
};

export type HealthImportResult = {
  source: string;
  filename: string;
  imported: number;
  skipped_duplicated: number;
  by_type: Record<string, number>;
  measurements_created: number;
  note: string;
};

export type HealthSample = {
  sample_type: string;
  start_at: string;
  value: number;
  unit: string;
  source: string;
};
