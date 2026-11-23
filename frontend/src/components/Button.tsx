import type { ComponentProps } from 'react'
import { Button as ButtonPrimitive } from './ui/button'

interface ButtonProps extends Omit<ComponentProps<typeof ButtonPrimitive>, 'variant'> {
  variant?: 'primary' | 'secondary' | 'ghost'
}

const variants = {
  primary: 'default',
  secondary: 'outline',
  ghost: 'ghost',
} satisfies Record<NonNullable<ButtonProps['variant']>, ComponentProps<typeof ButtonPrimitive>['variant']>

export function Button({ variant = 'secondary', type = 'button', asChild = false, ...rest }: ButtonProps) {
  return <ButtonPrimitive variant={variants[variant]} type={asChild ? undefined : type} asChild={asChild} {...rest} />
}
