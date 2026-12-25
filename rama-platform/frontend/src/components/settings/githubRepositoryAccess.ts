export type GitHubRepositoryPermissions = {
  admin?: boolean
  maintain?: boolean
  push?: boolean
  triage?: boolean
  pull?: boolean
}

export type GitHubRepositoryAccess = {
  level: 'admin' | 'maintain' | 'write' | 'triage' | 'read' | 'none' | 'unknown'
  label: string
  description: string
}

/**
 * GitHub's repository permissions are independent booleans. Resolve them to
 * the strongest effective permission so the UI never understates access.
 */
export function getGitHubRepositoryAccess(
  permissions?: GitHubRepositoryPermissions | null,
): GitHubRepositoryAccess {
  if (!permissions) {
    return {
      level: 'unknown',
      label: 'Not reported',
      description: 'GitHub did not return repository-level permissions for this repository.',
    }
  }
  if (permissions.admin) {
    return {
      level: 'admin',
      label: 'Admin',
      description: 'Can administer repository settings and manage repository access.',
    }
  }
  if (permissions.maintain) {
    return {
      level: 'maintain',
      label: 'Maintain',
      description: 'Can manage repository maintenance and many operational settings without full administration.',
    }
  }
  if (permissions.push) {
    return {
      level: 'write',
      label: 'Write',
      description: 'Can push commits and contribute changes to this repository.',
    }
  }
  if (permissions.triage) {
    return {
      level: 'triage',
      label: 'Triage',
      description: 'Can manage issues and pull requests without repository write access.',
    }
  }
  if (permissions.pull) {
    return {
      level: 'read',
      label: 'Read',
      description: 'Can view and clone this repository.',
    }
  }
  return {
    level: 'none',
    label: 'None',
    description: 'GitHub reported no repository-level permissions.',
  }
}
