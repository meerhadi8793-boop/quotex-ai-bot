---
name: TanStack Query mutation object in useEffect deps → infinite PUT cascade
description: Including the full useMutation result object in useEffect deps causes infinite API calls; use the stable mutate function instead and update refs before calling mutate.
---

## Rule
Never put the full `useMutation()` result object in a `useEffect` dependency array.
Only depend on the stable `mutate` function (destructured), or exclude it from deps entirely.
Always update the "last-saved" ref **before** calling `mutate()`, not in `onSuccess`.

## Why
TanStack Query changes the mutation object's identity on every state transition
(idle → isPending → isSuccess → idle). Each identity change re-fires any `useEffect`
that lists the object in its deps array. If `lastSaved.current` is only updated in
`onSuccess` (async), the effect re-fires before `onSuccess` runs, sees a mismatch,
calls `mutate()` again, causing another state change, ad infinitum. This produced
~25–100 PUT requests/second in the dashboard controls auto-save.

## How to apply
```tsx
// WRONG — full mutation object in deps causes cascade
const mutation = useUpdateFoo();
useEffect(() => {
  if (changed) mutation.mutate(data, { onSuccess: () => { lastSaved.current = data; } });
}, [dep1, dep2, mutation]); // ← mutation changes every render

// RIGHT — destructure stable mutate; update ref before calling
const { mutate: mutateFoo } = useUpdateFoo();
useEffect(() => {
  if (changed) {
    lastSaved.current = current; // optimistic update FIRST
    mutateFoo(data, { onError: () => toast.error("Failed") });
  }
// eslint-disable-next-line react-hooks/exhaustive-deps
}, [dep1, dep2]); // mutateFoo is stable; omit from deps to be safe
```

Also: initialise the `lastSaved` ref's debounced field (e.g. `confidenceMin`) to the
**initial state value** (not the server value), so the 400 ms debounce settling window
after initialisation doesn't produce a spurious mismatch PUT.
