import { ActionIcon, Badge, Button, Group, Menu, Stack, Text, Title } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconClipboardList,
  IconChecklist,
  IconDotsVertical,
  IconChevronDown,
  IconDownload,
  IconFiles,
  IconFileText,
  IconHistory,
  IconShieldCheck,
  IconTimeline,
  IconBulb,
  IconCompass,
} from "@tabler/icons-react";
import { useState } from "react";
import { Link, NavLink, Outlet, useParams } from "react-router-dom";
import { useUser } from "../features/access/session";
import { usePatients, validatePatient } from "../api/queries";
import { dataClassLabel } from "../lib/format";
import { useIsMobile } from "../lib/useIsMobile";
import styles from "./PatientPage.module.css";

const TABS = [
  { value: "documents", label: "Документы", icon: IconFileText },
  { value: "facts", label: "Факты", icon: IconChecklist },
  { value: "timeline", label: "Лента", icon: IconTimeline },
  { value: "hypotheses", label: "Гипотезы", icon: IconBulb },
  { value: "measurements", label: "Опросники", icon: IconClipboardList },
  { value: "files", label: "Файлы", icon: IconFiles },
  { value: "history", label: "История", icon: IconHistory },
];

export function PatientPage() {
  const { code = "" } = useParams();
  const { data: patients } = usePatients();
  const patient = patients?.find((p) => p.code === code);
  const mobile = useIsMobile();
  const canAssist = useUser().role !== "admin";
  const [checking, setChecking] = useState(false);

  const base = `/patients/${encodeURIComponent(code)}`;
  const exportUrl = `/api/patients/${encodeURIComponent(code)}/export.ttl`;
  const checkShacl = async () => {
    setChecking(true);
    try {
      const r = await validatePatient(code);
      notifications.show(
        r.conforms
          ? { color: "green", title: "Граф целостен", message: `Нарушений SHACL нет, троек: ${r.triples}` }
          : {
              color: "red",
              title: `Нарушений SHACL: ${r.violations.length}`,
              message: r.violations.slice(0, 3).map((v) => v.message).join("; "),
            },
      );
    } catch (e) {
      notifications.show({ color: "red", message: String((e as Error).message) });
    } finally {
      setChecking(false);
    }
  };

  return (
    <Stack gap="lg" className={styles.page}>
      <div className={styles.header}>
        <Group justify="space-between" wrap="nowrap" gap="sm" className={styles.identity}>
          <Stack gap={3} miw={0}>
            <Group gap="xs">
              <Title order={1} size="h2">{code}</Title>
              {patient && <Badge variant="light" color="gray">{dataClassLabel(patient.data_class)}</Badge>}
            </Group>
            {!!patient?.aliases.length && (
              <Text size="sm" c="dimmed">Имя в опросниках — {patient.aliases.join(", ")}</Text>
            )}
          </Stack>
          <Group gap={6} wrap="nowrap" style={{ flexShrink: 0 }}>
            {canAssist && (
              <Button component={Link} to={base + "/facts?view=assistance"} variant="light"
                size={mobile ? "xs" : "sm"} leftSection={<IconCompass size={17} aria-hidden />}>
                Помощник
              </Button>
            )}
            <Menu position="bottom-end" withinPortal>
              <Menu.Target>
                {mobile ? (
                  <ActionIcon variant="default" size="lg" aria-label="Действия с пациентом" loading={checking}>
                    <IconDotsVertical size={18} />
                  </ActionIcon>
                ) : (
                  <Button variant="default" rightSection={<IconChevronDown size={16} />} loading={checking}>
                    Действия с картой
                  </Button>
                )}
              </Menu.Target>
              <Menu.Dropdown>
                <Menu.Item leftSection={<IconShieldCheck size={16} />} onClick={checkShacl}>
                  Проверить целостность
                </Menu.Item>
                <Menu.Item leftSection={<IconDownload size={16} />} component="a" href={exportUrl} target="_blank">
                  Выгрузить RDF
                </Menu.Item>
              </Menu.Dropdown>
            </Menu>
          </Group>
        </Group>
        <nav className={styles.tabs} aria-label="Разделы карты">
          {TABS.map(item => (
            <NavLink key={item.value} to={base + "/" + item.value}>
              <item.icon size={16} stroke={1.8} aria-hidden />{item.label}
            </NavLink>
          ))}
        </nav>
      </div>
      <Outlet />
    </Stack>
  );
}
