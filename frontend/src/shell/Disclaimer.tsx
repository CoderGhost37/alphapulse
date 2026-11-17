import styles from './Disclaimer.module.css'

export function Disclaimer() {
  return (
    <footer className={styles.footer}>
      <p>
        Private tool. It shows suggestions from rules you set, not investment advice. You place
        every order yourself.
      </p>
    </footer>
  )
}
