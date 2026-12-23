export const MAX_CHAT_UPLOAD_FILES = 25;

export const SPECIAL_UPLOAD_NAMES = new Set([
  'dockerfile', 'makefile', 'cmakelists.txt', 'requirements.txt', 'go.mod', 'go.sum',
]);

export const CODE_UPLOAD_EXTENSIONS = [
  '.py', '.pyw', '.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.java', '.kt', '.kts',
  '.scala', '.groovy', '.gradle', '.clj', '.cljs', '.c', '.h', '.cpp', '.cc', '.cxx',
  '.hpp', '.hxx', '.cs', '.go', '.rs', '.php', '.rb', '.swift', '.dart', '.lua', '.r',
  '.sh', '.bash', '.zsh', '.ps1', '.bat', '.cmd', '.sql', '.pl', '.pm', '.ex', '.exs',
  '.erl', '.hrl', '.html', '.htm', '.css', '.scss', '.less', '.vue', '.svelte', '.json',
  '.jsonl', '.ipynb', '.yaml', '.yml', '.toml', '.xml', '.properties', '.conf', '.cfg',
  '.config', '.ini', '.dockerfile',
];

export const SUPPORTED_UPLOAD_EXTENSIONS = [
  '.pdf', '.docx', '.txt', '.log', '.md', '.markdown', '.rst', '.rtf', '.csv', '.tsv',
  '.xlsx', '.parquet', '.pptx', '.zip', '.png', '.jpg', '.jpeg', '.webp', '.gif',
  ...CODE_UPLOAD_EXTENSIONS,
];

export const isSupportedUploadName = (name = '') => {
  const lower = name.toLowerCase();
  return SPECIAL_UPLOAD_NAMES.has(lower)
    || lower.endsWith('.env.example')
    || SUPPORTED_UPLOAD_EXTENSIONS.some((extension) => lower.endsWith(extension));
};

export const UPLOAD_INPUT_ACCEPT = [
  ...SUPPORTED_UPLOAD_EXTENSIONS,
  ...SPECIAL_UPLOAD_NAMES,
  '.env.example',
].join(',');
