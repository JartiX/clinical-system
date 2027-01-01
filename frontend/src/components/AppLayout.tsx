import { ActionIcon, AppShell, Burger, Button, Drawer, Group, Stack } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { IconBook2, IconClipboardList, IconUpload, IconUsers, IconVocabulary } from "@tabler/icons-react";
import { useLayoutEffect } from "react";
import { Link, Outlet, useLocation, useMatch } from "react-router-dom";
import { Account } from "../features/access/Account";
import { UploadProvider, useUpload } from "../features/upload/UploadContext";
import { useCurrentPatientCode } from "../lib/useCurrentPatient";
import { useIsCompact, useIsMobile } from "../lib/useIsMobile";
import { Brand } from "./Brand";
import { PatientNav } from "./PatientNav";
import styles from "./Shell.module.css";

export function AppLayout() {
  return <UploadProvider><Shell /></UploadProvider>;
}

function Navigation({ close }: { close: () => void }) {
  const patient = useCurrentPatientCode();
  const home = useMatch("/");
  const library = useMatch("/guidelines");
  const glossary = useMatch("/terminology");
  const instruments = useMatch("/instruments");
  const items = [
    { path: "/", label: "Пациенты", icon: IconUsers, active: !!home || !!patient },
    { path: "/guidelines", label: "Рекомендации", icon: IconBook2, active: !!library },
    { path: "/terminology", label: "Словарь", icon: IconVocabulary, active: !!glossary },
    { path: "/instruments", label: "Шкалы", icon: IconClipboardList, active: !!instruments },
  ];
  return (
    <nav aria-label="Разделы системы" className={styles.nav}>
      {items.map(item => (
        <Link key={item.path} to={item.path} aria-current={item.active ? "page" : undefined} onClick={close}>
          <item.icon size={18} stroke={1.8} aria-hidden />{item.label}
        </Link>
      ))}
    </nav>
  );
}

function Shell() {
  const [opened, { open, close }] = useDisclosure();
  const upload = useUpload();
  const code = useCurrentPatientCode();
  const mobile = useIsMobile();
  const compact = useIsCompact();
  const { pathname } = useLocation();
  useLayoutEffect(() => { if (!compact) close(); }, [compact, close]);

  useLayoutEffect(() => {
    close();
    window.scrollTo({ top: 0, behavior: "instant" });
  }, [pathname, close]);

  return (
    <AppShell header={{ height: 64 }} padding={0}
      navbar={code ? { width: { md: 228, lg: 252 }, breakpoint: "md", collapsed: { mobile: true } } : undefined}>
      <AppShell.Header>
        <div className={styles.header}>
          <Group wrap="nowrap" gap="sm" miw={0}>
            {compact && <Burger opened={opened} onClick={open} size="sm" aria-label="Открыть меню" />}
            <Link to="/" className={styles.home}><Brand /></Link>
          </Group>
          {!compact && <Navigation close={close} />}
          <Group gap="xs" wrap="nowrap" className={styles.account}>
            {mobile ? (
              <ActionIcon size="lg" onClick={() => upload.open(code)} aria-label="Загрузить файлы">
                <IconUpload size={18} />
              </ActionIcon>
            ) : (
              <Button leftSection={<IconUpload size={17} />} onClick={() => upload.open(code)}>Загрузить файлы</Button>
            )}
            <Account />
          </Group>
        </div>
      </AppShell.Header>
      {code && !compact && <AppShell.Navbar p="sm"><PatientNav onNavigate={close} /></AppShell.Navbar>}
      <Drawer opened={opened && compact} onClose={close} title="Навигация" size={340}
        closeButtonProps={{ "aria-label": "Закрыть меню" }}>
        <Stack h="calc(100dvh - 92px)">
          <Navigation close={close} />
          <PatientNav onNavigate={close} />
        </Stack>
      </Drawer>
      <AppShell.Main>
        <div className={styles.workspace} data-patient={!!code}><Outlet /></div>
      </AppShell.Main>
    </AppShell>
  );
}
