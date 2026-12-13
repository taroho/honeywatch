/**
 * 送信元 IP の表示。onSelect があれば IP 詳細ページへ移るボタンとして描画する。
 */
interface IpLinkProps {
  ip: string;
  onSelect?: (ip: string) => void;
  className?: string;
}

export function IpLink({ ip, onSelect, className = "" }: IpLinkProps) {
  if (!onSelect) {
    return <span className={`font-mono ${className}`}>{ip}</span>;
  }
  return (
    <button
      type="button"
      onClick={(e) => {
        // 行全体がクリック可能な表でも、IP のクリックは IP 詳細への遷移だけにする
        e.stopPropagation();
        onSelect(ip);
      }}
      aria-label={`IP 詳細を表示: ${ip}`}
      className={`font-mono underline decoration-dotted underline-offset-2 hover:text-hw-accent ${className}`}
    >
      {ip}
    </button>
  );
}
