import config from './vite.config'
import {resolve} from 'node:path'
export default {
 ...config,
 cacheDir:resolve('..','.vite-react'),
 server:{host:'127.0.0.1',port:52733,strictPort:true,watch:{ignored:['**/node_modules/**','**/.vite-react/**']},
   fs:{allow:[resolve('..'),resolve('node_modules')]},
 },
 optimizeDeps:{entries:['probe.html']},
 build:{rollupOptions:{input:resolve('probe.html')}}
}
