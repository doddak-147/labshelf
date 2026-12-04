const apiOrigin = process.env.API_ORIGIN ?? 'http://127.0.0.1:8200';
const staticDemo = process.env.LABSHELF_STATIC_DEMO === '1';

export default {
  poweredByHeader: false,
  devIndicators: false,
  agentRules: false,
  experimental: { agentUpgrade: false },
  ...(staticDemo ? {
    output: 'export',
    basePath: process.env.NEXT_PUBLIC_LABSHELF_BASE_PATH ?? '',
    trailingSlash: true,
  } : {
    async rewrites() {
      return [{ source: '/api/:path*', destination: apiOrigin + '/api/:path*' }];
    },
  }),
};
