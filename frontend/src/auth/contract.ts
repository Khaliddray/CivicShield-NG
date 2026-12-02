import type { User, UserRole } from '../types';

/**
 * Single source of truth for the authentication wire contract.
 *
 * The backend returns roles as objects (`RoleOut`) with nested permission
 * objects. Older clients expected plain role strings, so every entry point
 * (login, registration, session restore and token refresh) funnels the raw
 * payload through `normalizeUser`.
 */

export const INSTITUTIONAL_ROLES: readonly UserRole[] = [
  'ANALYST',
  'VERIFICATION_OFFICER',
  'SECURITY_OFFICER',
  'ADMINISTRATOR',
] as const;

export interface RawPermission {
  id?: string;
  slug?: string;
  name?: string;
}

export interface RawRole {
  id?: string;
  name?: string;
  slug?: string;
  description?: string;
  permissions?: Array<RawPermission | string> | null;
}

interface RawUser {
  id?: string;
  email?: string;
  full_name?: string;
  phone_number?: string | null;
  state_of_residence?: string | null;
  is_active?: boolean;
  is_verified?: boolean;
  mfa_enabled?: boolean;
  created_at?: string;
  roles?: Array<RawRole | string> | null;
  role_names?: string[] | null;
  permissions?: Array<RawPermission | string> | null;
}

function permissionSlug(value: RawPermission | string): string | null {
  if (typeof value === 'string') return value;
  return value.slug ?? value.name ?? null;
}

function roleName(value: RawRole | string): string | null {
  if (typeof value === 'string') return value;
  return value.name ?? value.slug ?? null;
}

/** Normalize any supported UserOut shape into the frontend `User` model. */
export function normalizeUser(raw: unknown): User | null {
  if (!raw || typeof raw !== 'object') return null;
  const source = raw as RawUser;
  if (!source.id || !source.email) return null;

  const rawRoles = Array.isArray(source.roles) ? source.roles : [];
  const names = rawRoles
    .map(roleName)
    .filter((name): name is string => Boolean(name))
    .concat(source.role_names ?? []);
  const roles = Array.from(new Set(names)).filter((name): name is UserRole =>
    INSTITUTIONAL_ROLES.includes(name as UserRole) || name === 'CITIZEN',
  );

  const nestedPermissions = rawRoles.flatMap((role) =>
    typeof role === 'string' ? [] : (role.permissions ?? []),
  );
  const permissions = Array.from(
    new Set(
      [...nestedPermissions, ...(source.permissions ?? [])]
        .map(permissionSlug)
        .filter((slug): slug is string => Boolean(slug)),
    ),
  );

  return {
    id: source.id,
    email: source.email,
    full_name: source.full_name ?? source.email,
    phone_number: source.phone_number ?? null,
    state_of_residence: source.state_of_residence ?? null,
    roles,
    role_names: roles,
    role_details: rawRoles
      .filter((role): role is RawRole => typeof role !== 'string')
      .map((role) => ({
        id: role.id,
        name: roleName(role) ?? 'UNKNOWN',
        description: role.description,
        permissions: (role.permissions ?? []).map((permission) => ({
          id: typeof permission === 'string' ? undefined : permission.id,
          slug: permissionSlug(permission) ?? 'UNKNOWN',
        })),
      })),
    permissions,
    is_active: source.is_active ?? true,
    is_verified: source.is_verified ?? false,
  };
}

export function isInstitutionalUser(user: User | null): boolean {
  return Boolean(user?.roles?.some((role) => INSTITUTIONAL_ROLES.includes(role)));
}
