import { IconActivityHeartbeat } from "@tabler/icons-react";
import styles from "./Shell.module.css";

export function Brand() {
  return (
    <span className={styles.brand}>
      <span className={styles.mark}><IconActivityHeartbeat size={25} stroke={1.8} aria-hidden /></span>
      Клиническое рассуждение
    </span>
  );
}
