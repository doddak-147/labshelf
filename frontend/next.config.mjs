const apiOrigin = process.env.API_ORIGIN ?? 'http://127.0.0.1:8200';

export default {
  poweredByHeader: false,
  devIndicators: false,
  agentRules: false,
  experimental: { agentUpgrade: false },
  async rewrites() {
    return [{ source: '/api/:path*', destination: apiOrigin + '/api/:path*' }];
  },
};
