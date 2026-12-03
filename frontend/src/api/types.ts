// Named types for the API data, from the generated schema (pnpm gen:api).
import type { components } from "@/api/schema";

type Schemas = components["schemas"];

export type ContainerOut = Schemas["ContainerOut"];
export type ContainerDetail = Schemas["ContainerDetail"];
export type Group = Schemas["GroupOut"];
export type Health = ContainerOut["health"];
export type SecretState = Schemas["SecretState"];
export type Settings = Schemas["Settings"];
export type SettingsOut = Schemas["SettingsOut"];
export type PushState = Schemas["PushStateOut"];
export type PushSubscription = Schemas["PushSubscriptionOut"];
export type PasskeyState = Schemas["PasskeyStateOut"];
export type PasskeyItem = Schemas["PasskeyOut"];
export type PasskeyRegisterOptions = Schemas["PasskeyRegisterOptionsOut"];
export type PasskeyLoginOptions = Schemas["PasskeyLoginOptionsOut"];
export type RegistrationCredentialIn = Schemas["RegistrationCredentialIn"];
export type AuthenticationCredentialIn = Schemas["AuthenticationCredentialIn"];
export type SetupBegin = Schemas["SetupBeginOut"];
export type Severity = Schemas["Severity"];
export type Status = Schemas["Status"];
export type Update = Schemas["UpdateOut"];
export type Overview = Schemas["OverviewOut"];
export type VmOut = Schemas["VmOut"];
export type GroupUsage = Schemas["GroupUsage"];
export type ContainerUsage = Schemas["ContainerUsage"];
export type Sparklines = Schemas["SparklinesOut"];
export type Sparkline = Schemas["Sparkline"];
export type History = Schemas["HistoryOut"];
export type Chart = Schemas["ChartOut"];
export type Range = Schemas["RangeOut"];
export type RangeKey = Range["key"];
