"""API response hygiene — minimize ID exposure without breaking the product.

Policy (chosen for KRTime):
1. Keep UUID primary keys where the client must address a resource (CRUD, filters).
2. Never rely on hiding IDs for security — always enforce org/office RBAC.
3. Do not echo redundant IDs the client already knows (e.g. organization_id on
   every office/employee in the caller's tenant).
4. Screen BFF payloads return aggregates + display fields; omit unused UUID lists.
5. Prefer human codes (employee_code, office.code) for display.

Opaque public_id remapping is deferred until we need shareable external links.
"""
