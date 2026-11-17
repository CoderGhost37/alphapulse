export function resolve(specifier, context, nextResolve) {
  return nextResolve(specifier === 'typescript' ? '@typescript/typescript6' : specifier, context)
}
