import type { components } from "@/api/generated/schema";
import { apiGet, apiPost } from "@/api/client";

export type LoginRequest = components["schemas"]["LoginRequest"];
export type AccessTokenResponse = components["schemas"]["AccessTokenResponse"];
export type AuthenticatedUser = components["schemas"]["AuthenticatedUserResponse"] & {
  is_platform_operator: boolean;
};

export const authApi = {
  login(credentials: LoginRequest): Promise<AccessTokenResponse> {
    return apiPost("/auth/login", credentials);
  },
  me(): Promise<AuthenticatedUser> {
    return apiGet("/auth/me");
  },
};